"""Differential checks for immutable scalar-leaf nested AOT collections."""
from __future__ import annotations

import io
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from vanta.aot import AOTError, build_native, ct, emit_cpp
from vanta.bytecode import compile_source
from vanta.lang import VantaError, run

ROOT = Path(__file__).resolve().parents[1]
VM = ROOT / "runtime/build/vvm"
CXX = shutil.which("g++") or shutil.which("c++")
EXAMPLE = ROOT / "examples/p0_nested_collections.vanta"


@unittest.skipUnless(VM.is_file() and CXX, "build native VVM and install C++ compiler")
class NestedCollectionsParity(unittest.TestCase):
    def execute(self, source):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            artifact = tmp / "nested.vbc"
            artifact.write_text(compile_source(source), encoding="utf-8")
            vm = subprocess.run([str(VM), "run", str(artifact)], capture_output=True,
                                text=True, timeout=15)
            exe = build_native(source, tmp / "nested", cxx=CXX)
            aot = subprocess.run([str(exe)], capture_output=True, text=True, timeout=15)
            return vm, aot

    def test_all_scalar_leaves_and_snapshot(self):
        source = EXAMPLE.read_text(encoding="utf-8")
        out = io.StringIO()
        run(source, output=out)
        expected = ("[[1, 2], [], [3]]\n[[9]]\n6\n2\ntrue\ntrue\n"
                    "[[[α, x], []], [], [[x]]]\ntrue\nα\n"
                    "[[true, false], []]\ntrue\n[[0.0, 1.5], [], [-2.0]]\ntrue\n")
        self.assertEqual(out.getvalue(), expected)
        for result in self.execute(source):
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, expected)

    def test_nested_evaluation_order_and_distinct_values(self):
        source = """fn trace(n:Int)->Int { print(n); return n; }
        fn main() {
            let a = [[trace(1),trace(2)],[trace(3)]];
            let b = [[trace(4),trace(5)],[trace(6)]];
            print(a==b);
            print(a!=b);
            let c:List[List[Bool]]=[[true,false],[false]];
            let d:List[List[Bool]]=[[true,true],[false]];
            print(c==d);
            print(c==[[true,false],[false]]);
        }"""
        expected = "1\n2\n3\n4\n5\n6\nfalse\ntrue\nfalse\ntrue\n"
        out = io.StringIO()
        run(source, output=out)
        self.assertEqual(out.getvalue(), expected)
        for result in self.execute(source):
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, expected)

    def test_nested_index_checked(self):
        # The two levels are checked separately; empty row selection is legal,
        # reading an item from that empty row is not.
        source = "fn main(){let xs:List[List[Int]]=[[1],[]];print(xs[1][0]);}"
        with self.assertRaises(VantaError):
            run(source, output=io.StringIO())
        for result in self.execute(source):
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("out of bounds", result.stderr)
            self.assertEqual(result.stdout, "")

    def test_exact_depth_limit(self):
        depth = 16
        typ = "List[" * depth + "Int" + "]" * depth
        literal = "[" * depth + "42" + "]" * depth
        src = f"fn leaf(xs:{typ})->Int{{return xs{'[0]'*depth};}} fn main(){{print(leaf({literal}));}}"
        out = io.StringIO()
        run(src, output=out)
        self.assertEqual(out.getvalue(), "42\n")
        for result in self.execute(src):
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "42\n")

    def test_shared_tree_fuel_bound(self):
        # 13 levels of four shared handles each, separately constructed left
        # and right. Native physical storage remains small, but naive logical
        # recursive equality would visit far more than the default fuel.
        statements = ["let a0=[1];", "let b0=[1];"]
        for i in range(1, 13):
            for prefix in ("a", "b"):
                statements.append(f"let {prefix}{i}=["+",".join([f"{prefix}{i-1}"]*4)+"];")
        source = "fn main(){"+"".join(statements)+"print(a12==b12);}"
        for result in self.execute(source):
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("true", result.stdout)
            self.assertIn("budget", result.stderr)


class NestedCollectionsRejection(unittest.TestCase):
    def test_unsupported_types_and_depth_rejected(self):
        for typ in ("List["*17 + "Int" + "]"*17, "List[List[Unit]]",
                    "List[List[UntrustedString]]"):
            with self.subTest(typ=typ), self.assertRaises(AOTError):
                ct(typ)

    def test_mixed_nested_types_and_taint_rejected(self):
        cases = [
            'fn main(){let x:List[List[Int]]=[[1],[true]];}',
            'fn main(){let x:List[List[UntrustedString]]=[[untrusted("input")]];print(x);}',
            'fn main(){let x:List[List[Int]]=[[1]];x=[[2]];}',
            'fn main(){let x:List[List[Int]]=[[1]];let y:List[List[Float]]=[[1.0]];print(x==y);}',
            'fn main(){let empty=[[]];}'
        ]
        for source in cases:
            with self.subTest(source=source), self.assertRaises(VantaError):
                emit_cpp(source)
            with self.subTest(source=source), self.assertRaises(VantaError):
                compile_source(source)
            with self.subTest(source=source), self.assertRaises(VantaError):
                run(source, output=io.StringIO())


if __name__ == "__main__":
    unittest.main()
