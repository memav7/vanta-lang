"""Bounded guest fanout: AST, native stack VM and AOT parity."""
import io
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from vanta.aot import build_native
from vanta.bytecode import compile_source
from vanta.lang import RuntimeError, TypeError, check, run

ROOT = Path(__file__).resolve().parents[1]
VM = ROOT / "runtime/build/vvm"
SRC = """
fn sq(x:Int)->Int {return x*x;}
fn timesFour(x:Int)->Int {return sq(x)*4;}
fn main() {
    let empty = await async sq([]);
    let values = await async timesFour([3, -2, 9, 0, 7, 3]);
    print(empty);
    print(values);
}
"""


class GuestAsyncTests(unittest.TestCase):
    def test_interpreter(self):
        buf = io.StringIO()
        run(SRC, output=buf)
        self.assertEqual(buf.getvalue(), "[]\n[36, 16, 324, 0, 196, 36]\n")

    def test_source_rejects_effects_and_nested_tasks(self):
        for fn in (
            'fn work(x:Int)->Int{print(x);return x;}',
            'fn helper(x:Int)->Int{print(x);return x;} fn work(x:Int)->Int{return helper(x);}',
            'fn helper(x:Int)->Int{return x;} fn work(x:Int)->Int{return (await async helper([x]))[0];}',
            'fn work(x:Bool)->Int{return 0;}',
        ):
            with self.subTest(fn=fn), self.assertRaises(TypeError):
                check(fn + 'fn main(){print(await async work([1]));}')

    def test_bounds_and_atomic_failure(self):
        args = ",".join("1" for _ in range(33))
        for src in (
            'fn work(x:Int)->Int{return x;} fn main(){print(await async work(['+args+']));}',
            'fn work(x:Int)->Int{if x==0 {throw 7;}return x;} fn main(){try {print(await async work([2,0,3]));}catch(e:Int){print(e);}}',
            'fn work(x:Int)->Int{while true {} return x;} fn main(){print(await async work([1,2]));}',
        ):
            buf = io.StringIO()
            with self.subTest(src=src), self.assertRaises(RuntimeError):
                run(src, output=buf, max_steps=1000)
            self.assertEqual(buf.getvalue(), "")

    @unittest.skipUnless(VM.exists(), "build native runtime first")
    def test_native_and_verifier(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"p.vbc"
            p.write_text(compile_source(SRC))
            proc = subprocess.run([str(VM), "run", str(p)], capture_output=True, text=True, timeout=15)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout, "[]\n[36, 16, 324, 0, 196, 36]\n")
            # Replace a valid worker return with a validly typed PRINT and
            # return sequence. Source checker is bypassed; VM must reject.
            p.write_text(compile_source(SRC).replace(
                "LOAD 0\nLOAD 0\nMUL\nRET",
                "LOAD 0\nPRINT\nPOP\nLOAD 0\nRET", 1))
            self.assertNotEqual(subprocess.run([str(VM), "verify", str(p)],capture_output=True,timeout=10).returncode,0)
            # Native capability hidden in dead worker code is still rejected.
            p.write_text(compile_source(SRC).replace("MUL\nRET\nPUSHU",
                "MUL\nRET\nPUSHI 0\nLIST 1\nCALL parallelSquares 1\nPOP\nPUSHU",1))
            self.assertNotEqual(subprocess.run([str(VM), "verify", str(p)],capture_output=True,timeout=10).returncode,0)
            # Well-typed hostile nested dispatch is forbidden transitively.
            p.write_text(compile_source(SRC).replace("LOAD 0\nLOAD 0\nMUL\nRET",
                "LOAD 0\nLIST 1\nASYNCMAP sq\nPUSHI 0\nINDEX\nRET",1))
            self.assertNotEqual(subprocess.run([str(VM), "verify", str(p)],capture_output=True,timeout=10).returncode,0)
            infinite = 'fn work(x:Int)->Int{while true {} return x;} fn main(){print(await async work([1,2]));}'
            p.write_text(compile_source(infinite))
            fail=subprocess.run([str(VM),"run",str(p),"--max-steps","1000"],capture_output=True,timeout=10)
            self.assertNotEqual(fail.returncode,0)
            self.assertEqual(fail.stdout,b"")
            deadline=subprocess.run([str(VM),"run",str(p),"--max-steps","100000000",
                                     "--timeout-ms","10"],capture_output=True,timeout=5)
            self.assertNotEqual(deadline.returncode,0)
            self.assertEqual(deadline.stdout,b"")

    @unittest.skipUnless(shutil.which("g++") or shutil.which("clang++"), "C++ compiler required")
    def test_aot(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe=build_native(SRC,Path(tmp)/"aot")
            proc=subprocess.run([str(exe)],capture_output=True,text=True,timeout=15)
            self.assertEqual(proc.returncode,0,proc.stderr)
            self.assertEqual(proc.stdout,"[]\n[36, 16, 324, 0, 196, 36]\n")
