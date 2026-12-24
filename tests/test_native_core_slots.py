"""Lexical slot reuse: source semantics, independent native verification and budgets."""
import io
from pathlib import Path
import unittest

from vanta.__main__ import native_library
from vanta.bytecode import compile_source
from vanta.embed import Program, Limits
from vanta.lang import run

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "runtime/build" / ("libvanta_embed.dylib" if __import__("sys").platform == "darwin" else "libvanta_embed.so")


def slots(artifact, name):
    return next(int(line.split()[3]) for line in artifact.splitlines()
                if line.startswith("FUNC " + name + " "))


class SlotLowering(unittest.TestCase):
    def test_sequential_scopes_and_distinct_types(self):
        src = """fn main() -> Int {
          let outer = 7;
          if true { let x = outer + 1; print(x); }
          if false { let y = "other"; print(y); }
          else { let y = true; print(y); }
          let result = outer + 2;
          return result;
        }"""
        code = compile_source(src)
        self.assertEqual(slots(code, "main"), 2)
        self.assertEqual(code, compile_source(src))
        if LIB.is_file():
            out = io.StringIO()
            expected = run(src, natives=native_library(), output=out)
            with Program(code.encode(), library=LIB) as p:
                actual = p.invoke("main")
            self.assertEqual((actual.value, actual.stdout), (expected, out.getvalue()))

    def test_many_disjoint_scopes_have_bounded_frame(self):
        src = "fn main() -> Int { var x = 0;" + "".join(
            f"if true {{ let local = {i}; x = x + local; }}" for i in range(150)
        ) + "return x; }"
        code = compile_source(src)
        self.assertEqual(slots(code, "main"), 2)
        if LIB.is_file():
            with Program(code.encode(), library=LIB) as p:
                self.assertEqual(p.invoke("main", limits=Limits(allocation_bytes=65536)).value, sum(range(150)))

    @unittest.skipUnless(LIB.is_file(), "build native embed first")
    def test_nested_loops_snapshot_and_reuse(self):
        src = """fn main() -> Int {
          var xs = [1,2,3];
          var total = 0;
          for n in xs {
            xs = [99];
            for m in [4,5] { let product = n*m; total = total + product; }
            if true { let n = "shadow"; print(n); }
          }
          for n in xs { total=total+n; }
          let result = total+1;
          return result;
        }"""
        code = compile_source(src)
        # two outer bindings + three hidden slots per active loop + product
        self.assertEqual(slots(code, "main"), 9)
        out = io.StringIO()
        expected = run(src, natives=native_library(), output=out)
        with Program(code.encode(), library=LIB) as p:
            actual = p.invoke("main")
        self.assertEqual(actual.value, 154)
        self.assertEqual((actual.value, actual.stdout), (expected, out.getvalue()))


if __name__ == "__main__":
    unittest.main()
