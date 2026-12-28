"""Opt-in register VM CLI and embedding integration tests."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from vanta.bytecode import compile_source
from vanta.embed import Program, Limits, EmbedError

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "runtime/build" / ("libvanta_embed.dylib" if sys.platform == "darwin" else "libvanta_embed.so")
VM = ROOT / "runtime/build/vvm"
SOURCE = """
fn sum(n: Int) -> Int {
    var i=0; var total=0;
    while i < n { total=total+i; i=i+1; }
    return total;
}
fn half(x: Float) -> Float { return x / 2.0; }
fn mixed(x: Int, y: Float) -> Bool { return x > y; }
fn main() { print("register compatible"); }
fn asyncWorker(x:Int)->Int {return x;}
fn unsupported() -> Int { let xs=await async asyncWorker([1]); return xs[0]; }
fn decorate(x:String)->String { print([x,"☃"]); return x+"!"; }
fn opaque(x:String)->UntrustedString{return untrusted(x);}
fn tainted(x:String)->Int { let ignored=opaque(x); return 7; }
fn search()->Int { return binarySearch(sortInts([3,1,2]), 2); }
fn result() -> Int { return sum(100); }
fn endless() { while true { } }
fn boom(n:Int)->Int { throw n; }
fn recover(n:Int)->Int { try { return 10+boom(n); } catch(code:Int){return code+1;} }
fn protected(n:Int)->Int { try {return n+1;} catch(code:Int){return 23;} }
fn final()->Int { try {return boom(3);} finally { return 19; } }
fn rows()->List[List[Int]] { return [[4,5],[9]]; }
fn col(x:List[List[Int]],n:Int)->Int { return x[0][n]; }
fn nested(n:Int)->Int { return col(rows(),n); }
fn same()->Bool { return rows()==rows(); }
"""

@unittest.skipUnless(LIB.is_file() and VM.is_file(), "build with make runtime embed")
class RegisterIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bytecode = compile_source(SOURCE).encode("utf-8")

    def register(self, entry):
        return Program(self.bytecode, library=LIB, engine="register", entrypoint=entry)

    def test_reusable_pinned_entry(self):
        with self.register("sum") as reg, Program(self.bytecode, library=LIB) as stack:
            for n in range(100):
                out = reg.invoke("sum", n)
                self.assertEqual(out, stack.invoke("sum", n))
            with self.assertRaises(EmbedError) as error:
                reg.invoke("result")
            self.assertEqual(error.exception.code, 1)
            for lim in (Limits(steps=1), Limits(allocation_bytes=1)):
                with self.assertRaises(EmbedError) as error:
                    reg.invoke("sum", 1000, limits=lim)
                self.assertEqual(error.exception.code, 3)
            self.assertEqual(reg.invoke("sum", 100).value, 4950)

    def test_floating_and_deadline(self):
        with self.register("half") as p:
            self.assertEqual(p.invoke("half", 1.25).value, 0.625)
        with self.register("mixed") as p:
            self.assertIs(p.invoke("mixed", 9007199254740993, 9007199254740992.0).value, True)
        with self.register("endless") as p:
            with self.assertRaises(EmbedError) as error:
                p.invoke("endless", timeout_ms=1, limits=Limits(steps=100_000_000))
            self.assertEqual(error.exception.code, 7)

    def test_guest_exceptions_and_fatal_traps(self):
        with self.register("recover") as p:
            self.assertEqual(p.invoke("recover", 50).value, 51)
            self.assertEqual(p.invoke("recover", -1).value, 0)
        with self.register("final") as p:
            self.assertEqual(p.invoke("final").value, 19)
        with self.register("protected") as p:
            with self.assertRaises(EmbedError) as error:
                p.invoke("protected", 2**63-1)
            self.assertEqual(error.exception.code, 3)
        with self.register("boom") as p:
            with self.assertRaises(EmbedError) as error:
                p.invoke("boom", 999)
            self.assertEqual(error.exception.code, 3)
            self.assertNotIn("999", str(error.exception))

    def test_nested_immutable_list_arena(self):
        with self.register("nested") as p:
            self.assertEqual(p.invoke("nested", 1).value, 5)
            for args, limits in [((2,), Limits()), ((0,), Limits(list_items=1)), ((0,), Limits(allocation_bytes=1))]:
                with self.assertRaises(EmbedError) as error:
                    p.invoke("nested", *args, limits=limits)
                self.assertEqual(error.exception.code, 3)
        with self.register("same") as p:
            self.assertIs(p.invoke("same").value, True)
        with self.assertRaises(EmbedError) as error:
            self.register("rows")
        self.assertEqual(error.exception.code, 4)

    def test_fail_closed(self):
        with self.assertRaises(EmbedError) as error:
            self.register("unsupported")  # unsupported native, no fallback
        self.assertEqual(error.exception.code, 2)
        with self.assertRaises(EmbedError) as error:
            self.register("missing")
        self.assertEqual(error.exception.code, 1)
        with self.assertRaises(EmbedError) as error:
            Program(self.bytecode + b"trailing", library=LIB, engine="register", entrypoint="sum")
        self.assertEqual(error.exception.code, 2)
        with self.assertRaises(ValueError):
            Program(self.bytecode, library=LIB, engine="register")

    def test_text_output_and_native_parity(self):
        with Program(self.bytecode, library=LIB) as stack, self.register("decorate") as reg:
            value="é☃\x00"
            self.assertEqual(reg.invoke("decorate", value), stack.invoke("decorate", value))
            for limits in (Limits(string_bytes=6), Limits(output_bytes=2), Limits(allocation_bytes=100)):
                with self.assertRaises(EmbedError):
                    reg.invoke("decorate", value, limits=limits)
        with self.register("tainted") as reg:
            self.assertEqual(reg.invoke("tainted","hidden").value, 7)
        with self.assertRaises(EmbedError) as error:
            self.register("opaque")
        self.assertEqual(error.exception.code, 4)
        with self.register("search") as reg:
            self.assertEqual(reg.invoke("search").value, 1)

    def test_source_structured_examples(self):
        for name in ("p0_function_values.vanta","p0_generics_closures.vanta","p0_nested_collections.vanta"):
            with self.subTest(name=name):
                bc=compile_source((ROOT/"examples"/name).read_text(encoding="utf-8")).encode("utf-8")
                with Program(bc, library=LIB) as stack, Program(bc, library=LIB, engine="register", entrypoint="main") as reg:
                    self.assertEqual(reg.invoke("main"), stack.invoke("main"))

    def test_compact_native_examples(self):
        for name in ("compact_data.vanta","compact_compute.vanta","v06_columnar.vanta","v07_simd.vanta"):
            with self.subTest(name=name):
                bc=compile_source((ROOT/"examples"/name).read_text(encoding="utf-8")).encode("utf-8")
                with Program(bc, library=LIB) as stack, Program(bc, library=LIB, engine="register", entrypoint="main") as reg:
                    self.assertEqual(reg.invoke("main"), stack.invoke("main"))
                    with self.assertRaises(EmbedError):
                        reg.invoke("main", limits=Limits(allocation_bytes=100))
                    self.assertEqual(reg.invoke("main"), stack.invoke("main"))

    def test_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifact = Path(tmp) / "module.vbc"
            artifact.write_bytes(self.bytecode)
            def call(*args):
                return subprocess.run([str(VM), "run", str(artifact), *args], capture_output=True, text=True, timeout=10)
            self.assertEqual(call().stdout, "register compatible\n")
            got = call("--engine", "register", "--entry", "result")
            self.assertEqual((got.returncode, got.stdout), (0, "4950\n"), got.stderr)
            printed = call("--engine", "register")
            self.assertEqual((printed.returncode, printed.stdout), (0, "register compatible\n"), printed.stderr)
            rejected = call("--engine", "register", "--entry", "unsupported")
            self.assertNotEqual(rejected.returncode, 0)
            self.assertEqual(rejected.stdout, "")
            self.assertNotEqual(call("--entry", "result").returncode, 0)
            self.assertNotEqual(call("--engine", "register", "--entry", "result", "--max-steps", "1").returncode, 0)
