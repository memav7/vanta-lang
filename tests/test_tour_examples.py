"""Golden-output tests for the developer tour in examples/tour.

Every tour program must print exactly its .expected file on the source
interpreter, the native VVM and (when a C++ compiler is present) the AOT
backend, so published usage examples cannot drift from real behaviour.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOUR = ROOT / "examples" / "tour"
VM = ROOT / "runtime" / "build" / "vvm"
LIB = ROOT / "runtime" / "build" / ("libvanta_embed.dylib" if sys.platform == "darwin" else "libvanta_embed.so")
CXX = os.environ.get("CXX") or shutil.which("c++") or shutil.which("g++") or shutil.which("clang++")
PROGRAMS = sorted(TOUR.glob("*.vanta"))


def cli(*args, timeout=120):
    return subprocess.run([sys.executable, "-m", "vanta", *args], cwd=ROOT, text=True,
                          capture_output=True, timeout=timeout)


def expected(path):
    return path.with_suffix(".expected").read_text(encoding="utf-8")


class TourInventory(unittest.TestCase):
    def test_every_example_has_expected_output(self):
        self.assertGreaterEqual(len(PROGRAMS), 8)
        for path in [*PROGRAMS, *TOUR.glob("*.py")]:
            with self.subTest(example=path.name):
                self.assertTrue(path.with_suffix(".expected").is_file())


class TourInterpreter(unittest.TestCase):
    def test_interpreter_output(self):
        for path in PROGRAMS:
            with self.subTest(example=path.name):
                result = cli("run", str(path))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, expected(path))


@unittest.skipUnless(VM.is_file() and os.access(VM, os.X_OK), "build native runtime with make runtime")
class TourVM(unittest.TestCase):
    def test_vm_output(self):
        for path in PROGRAMS:
            with self.subTest(example=path.name):
                result = cli("run", str(path), "--engine", "vm")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, expected(path))

    def test_unit_test_runner(self):
        result = cli("test", str(TOUR / "08_tests.vanta"))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("3/3 passed", result.stdout)


@unittest.skipUnless(CXX, "C++ compiler unavailable")
class TourAOT(unittest.TestCase):
    def test_aot_output(self):
        with tempfile.TemporaryDirectory() as temp:
            for path in PROGRAMS:
                with self.subTest(example=path.name):
                    binary = Path(temp) / path.stem
                    built = cli("aot", str(path), "-o", str(binary), timeout=300)
                    self.assertEqual(built.returncode, 0, built.stderr)
                    result = subprocess.run([str(binary)], text=True, capture_output=True, timeout=30)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, expected(path))


@unittest.skipUnless(LIB.is_file(), "build embedding library with make embed")
class TourEmbedding(unittest.TestCase):
    def test_python_embedding_example(self):
        script = TOUR / "09_embed_policy.py"
        result = subprocess.run([sys.executable, str(script)], cwd=ROOT, text=True,
                                capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, expected(script))


if __name__ == "__main__":
    unittest.main()
