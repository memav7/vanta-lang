"""Core scalar conversions: intToString, floatToString, boolToString, intDiv,
truncateToInt, floorToInt, ceilToInt and roundToInt.

The source interpreter, the native VVM, the AOT backend and the embedding ABI
must produce identical text and identical fatal faults. Randomized cases are
checked against Python's exact integer arithmetic as the reference.
"""
import math
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import unittest

from vanta import core_natives

ROOT = Path(__file__).resolve().parents[1]
VM = ROOT / "runtime" / "build" / "vvm"
LIB = ROOT / "runtime" / "build" / ("libvanta_embed.dylib" if sys.platform == "darwin" else "libvanta_embed.so")
CXX = os.environ.get("CXX") or shutil.which("c++") or shutil.which("g++") or shutil.which("clang++")
INT_MIN, INT_MAX = -(1 << 63), (1 << 63) - 1
HAVE_VM = VM.is_file() and os.access(VM, os.X_OK)


def int_lit(n):
    # -2**63 has no positive literal; build it with checked arithmetic.
    return "(-9223372036854775807 - 1)" if n == INT_MIN else f"({n})"


def float_lit(x):
    text = repr(float(x))
    return f"(0.0 - {text[1:]})" if text.startswith("-") else text


def round_half_away(x):
    t = math.trunc(x)
    return t + (1 if x > 0 else -1) if abs(x - t) >= 0.5 else t


def cases(seed=20261228, count=150):
    rng = random.Random(seed)
    ints = [0, 1, -1, 2, -2, 7, -7, 17, -17, INT_MAX, INT_MIN, INT_MAX - 1, INT_MIN + 1]
    ints += [rng.randint(INT_MIN, INT_MAX) for _ in range(count)]
    ints += [rng.randint(-1000, 1000) for _ in range(count)]
    divs = [d for d in ints if d] + [3, -3, 1, -1, 1 << 32, -(1 << 32)]
    floats = [0.0, -0.0, 0.5, -0.5, 1.5, -1.5, 2.5, -2.5, 0.49999999999999994, -0.49999999999999994,
              1e15 + 0.5, 4503599627370495.5, 9007199254740993.0, 2.0 ** 62, -(2.0 ** 63),
              9223372036854774784.0, 0.1 + 0.2, 1e-300, 123456.789, -987.654321, 3.0e-7]
    floats += [rng.uniform(-1e6, 1e6) for _ in range(count)]
    floats += [rng.uniform(-9.2e18, 9.2e18) for _ in range(count // 3)]
    pairs = [(rng.choice(ints), rng.choice(divs)) for _ in range(count * 2)]
    pairs = [(a, b) for a, b in pairs if not (a == INT_MIN and b == -1)]
    return ints, floats, pairs


def program_and_expected():
    ints, floats, pairs = cases()
    lines, want = [], []
    for n in ints:
        lines.append(f"print(intToString({int_lit(n)}));"); want.append(str(n))
    for x in floats:
        lines.append(f"print(floatToString({float_lit(x)}) == \"\" + floatToString({float_lit(x)}));"); want.append("true")
        lines.append(f"print(truncateToInt({float_lit(x)}));"); want.append(str(math.trunc(x)))
        lines.append(f"print(floorToInt({float_lit(x)}));"); want.append(str(math.floor(x)))
        lines.append(f"print(ceilToInt({float_lit(x)}));"); want.append(str(math.ceil(x)))
        lines.append(f"print(roundToInt({float_lit(x)}));"); want.append(str(round_half_away(x)))
    for a, b in pairs:
        lines.append(f"print(intDiv({int_lit(a)}, {int_lit(b)}));"); want.append(str(a // b))
        # Floor-division identity with Vanta's floor-modulo `%`, where the
        # intermediate q*b (= a - a%b) itself fits in Int; otherwise checked
        # arithmetic correctly faults on the product.
        if INT_MIN <= (a // b) * b <= INT_MAX:
            lines.append(f"print(intDiv({int_lit(a)}, {int_lit(b)}) * {int_lit(b)} + {int_lit(a)} % {int_lit(b)} == {int_lit(a)});")
            want.append("true")
    lines += ['print(boolToString(true) + "/" + boolToString(1 > 2));']
    want += ["true/false"]
    # floatToString must equal print's own text: compare against interpreter print.
    lines += [f"print(floatToString({float_lit(x)}));" for x in floats]
    want += [None] * len(floats)
    # Split main into helper functions to respect per-function instruction caps.
    chunks = [lines[i:i + 150] for i in range(0, len(lines), 150)]
    source = "".join(f"fn part{i}() {{\n" + "\n".join(c) + "\n}\n" for i, c in enumerate(chunks))
    source += "fn main() {\n" + "\n".join(f"part{i}();" for i in range(len(chunks))) + "\n}\n"
    return source, want, floats


def cli(*args, timeout=300):
    return subprocess.run([sys.executable, "-m", "vanta", *args], cwd=ROOT, text=True,
                          capture_output=True, timeout=timeout)


class CoreConversions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.source, cls.want, cls.floats = program_and_expected()
        cls.path = Path(cls.temp.name) / "conversions.vanta"
        cls.path.write_text(cls.source, encoding="utf-8")
        cls.reference = cli("run", str(cls.path), "--max-steps", "1000000")

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def float_texts(self):
        # floatToString(x) must be exactly what `print(x)` shows.
        source = "fn main() {\n" + "\n".join(f"print({float_lit(x)});" for x in self.floats) + "\n}\n"
        path = Path(self.temp.name) / "floats.vanta"
        path.write_text(source, encoding="utf-8")
        result = cli("run", str(path), "--max-steps", "1000000")
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.splitlines()

    def test_interpreter_matches_reference(self):
        self.assertEqual(self.reference.returncode, 0, self.reference.stderr)
        got = self.reference.stdout.splitlines()
        self.assertEqual(len(got), len(self.want))
        printed = iter(self.float_texts())
        for i, (g, w) in enumerate(zip(got, self.want)):
            self.assertEqual(g, w if w is not None else next(printed), f"line {i + 1}")

    @unittest.skipUnless(HAVE_VM, "build native runtime with make runtime")
    def test_vm_matches_interpreter(self):
        result = cli("run", str(self.path), "--engine", "vm", "--max-steps", "1000000")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, self.reference.stdout)

    @unittest.skipUnless(CXX, "C++ compiler unavailable")
    def test_aot_matches_interpreter(self):
        binary = Path(self.temp.name) / "conversions"
        built = cli("aot", str(self.path), "-o", str(binary))
        self.assertEqual(built.returncode, 0, built.stderr)
        result = subprocess.run([str(binary)], text=True, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, self.reference.stdout)


FAULTS = {
    "fn main(){ let z = 0; print(intDiv(5, z)); }": "division by zero",
    "fn main(){ print(intDiv(-9223372036854775807 - 1, -1)); }": "integer overflow",
    "fn main(){ print(roundToInt(1e19)); }": "Float to Int conversion out of range",
    "fn main(){ print(truncateToInt(0.0 - 9223372036854777856.0)); }": "Float to Int conversion out of range",
    "fn main(){ print(floorToInt(9223372036854775807.0)); }": "Float to Int conversion out of range",
}


class CoreFaults(unittest.TestCase):
    def run_all(self, source):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "fault.vanta"
            path.write_text(source, encoding="utf-8")
            runs = {"interpreter": cli("run", str(path))}
            if HAVE_VM:
                runs["vm"] = cli("run", str(path), "--engine", "vm")
            if CXX:
                binary = Path(temp) / "fault"
                built = cli("aot", str(path), "-o", str(binary))
                self.assertEqual(built.returncode, 0, built.stderr)
                runs["aot"] = subprocess.run([str(binary)], text=True, capture_output=True, timeout=30)
            return runs

    def test_faults_identical_on_every_engine(self):
        for source, message in FAULTS.items():
            for engine, result in self.run_all(source).items():
                with self.subTest(source=source, engine=engine):
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, "")
                    self.assertIn(message, result.stderr)

    def test_static_rules(self):
        for source, message in {
            "fn main(){ print(truncateToInt(5)); }": "expected Float, received Int",
            "fn main(){ print(intToString(1.5)); }": "expected Int, received Float",
            "fn intDiv(a: Int, b: Int) -> Int { return a; } fn main(){}": "reserved",
            'fn main(){ print(intToString(untrusted("1"))); }': "expected Int",
        }.items():
            with self.subTest(source=source):
                with tempfile.TemporaryDirectory() as temp:
                    path = Path(temp) / "bad.vanta"
                    path.write_text(source, encoding="utf-8")
                    result = cli("check", str(path))
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(message, result.stderr + result.stdout)

    def test_python_reference_helpers(self):
        self.assertEqual(core_natives.round_half_away(0.49999999999999994), 0)
        self.assertEqual(core_natives.round_half_away(-2.5), -3)
        self.assertEqual(core_natives.int_div(-7, 2), -4)


@unittest.skipUnless(LIB.is_file(), "build embedding library with make embed")
class CoreEmbedding(unittest.TestCase):
    def test_conversions_through_c_abi(self):
        from vanta.embed import EmbedError, Program
        source = """
fn label(score: Int, ratio: Float) -> String {
    return "score " + intToString(score) + ", ratio " + floatToString(ratio);
}
fn buckets(total: Int, size: Int) -> Int { return intDiv(total + size - 1, size); }
fn cents(amount: Float) -> Int { return roundToInt(amount * 100.0); }
fn main() {}
"""
        with Program.compile(source) as program:
            self.assertEqual(program.invoke("label", -3, 0.25).value, "score -3, ratio 0.25")
            self.assertEqual(program.invoke("buckets", 101, 10).value, 11)
            self.assertEqual(program.invoke("cents", 19.995).value, round_half_away(19.995 * 100.0))
            with self.assertRaises(EmbedError):
                program.invoke("buckets", 1, 0)


if __name__ == "__main__":
    unittest.main()
