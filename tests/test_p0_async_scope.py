"""Independent continuation, bounded admission and linear scope verification."""
import io
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest

from vanta.async_batch import Batch, AdmissionError
from vanta.aot import build_native
from vanta.bytecode import compile_source
from vanta.lang import TypeError, RuntimeError, check, run
from vanta.embed import Program, Limits, EmbedError

ROOT=Path(__file__).resolve().parents[1]
VM=ROOT/"runtime/build/vvm"
SRC="""
fn square(x:Int)->Int{return x*x;}
fn sum(xs:List[Int])->Int {
    var out=0;
    for n in xs {out=out+n;}
    return out;
}
fn main(){
    var values=[1,2,3];
    var work=0;
    async results = square(values) {
        values=[9];
        for n in [1,2,3,4] {work=work+n;}
        if(work==10){print(work);}
    }
    print(results);
    print(values);
    async empty = square([]) { print(42); }
    print(empty);
    async again = square([4]) { work=work+1; }
    print(sum(again));
}
"""
EXPECTED="10\n[1, 4, 9]\n[9]\n42\n[]\n16\n"
THROW="""
fn infinite(x:Int)->Int{while true {} return x;}
fn parent()->Int{async xs = infinite([0,1,2,3]) {throw 7;} return 0;}
fn main(){try {print(parent());} catch(e:Int){print(e);} print(42);}
"""
FAULT="""
fn failing(x:Int)->Int{if(x==0){throw 9;} return x;}
fn main(){async xs = failing([1,0,2]) {print(7);} print(xs);}
"""

class GuestScopeTests(unittest.TestCase):
    def test_ast_snapshot_continuation_and_reuse(self):
        out=io.StringIO(); run(SRC,output=out)
        self.assertEqual(out.getvalue(),EXPECTED)
        # Parent error cancels and joins pending work before caller handles it.
        out=io.StringIO(); run(THROW,output=out,max_steps=100_000_000)
        self.assertEqual(out.getvalue(),"7\n42\n")

    def test_ast_failure_no_partial_results(self):
        out=io.StringIO()
        with self.assertRaisesRegex(RuntimeError,"async task failed"):
            run(FAULT,output=out)
        self.assertEqual(out.getvalue(),"7\n")

    def test_scope_rejects_invalid_source(self):
        prefix='fn square(x:Int)->Int{return x*x;} '
        for src in (
            'fn main(){async xs = square([1]) {print(xs);} }',
            'fn main(){async xs = square([1]) {return;} }',
            'fn main(){try {async xs = square([1]) {} } catch(e:Int){} }',
            'fn main(){async xs = square([1]) {try {throw 1;}catch(e:Int){} } }',
            'fn main(){async xs = square([1]) {async ys = square([2]) {} } }',
            'fn main(){async xs = square([1]) {print(await async square([2]));} }',
            'fn main(){async xs = square([1]) {} xs=[2];}',
            'fn worker(x:Int)->Int{async xs = square([1]){}return x;}fn main(){async ys=worker([1]){}}',
            'fn worker(x:Int)->Int{print(x);return x;}fn main(){async ys=worker([1]){}}',
        ):
            with self.subTest(src=src),self.assertRaises(TypeError):check(prefix+src)

    def test_ast_admission_bounded(self):
        release=threading.Event()
        entered=threading.Event()
        lock=threading.Lock()
        active=0
        peak=0
        batches=[]
        def gated(x,cancelled):
            nonlocal active,peak
            with lock:
                active+=1;peak=max(peak,active)
                if active==4:entered.set()
            try:
                if not release.wait(5):
                    raise AssertionError("test gate not released")
                return x
            finally:
                with lock:active-=1
        try:
            for _ in range(4):batches.append(Batch(range(32),gated))
            self.assertTrue(entered.wait(5))
            with self.assertRaisesRegex(AdmissionError,"capacity"):
                Batch([0],gated)
        finally:
            release.set()
            for batch in batches:batch.join()
        self.assertEqual(peak,4)
        with Batch([3],lambda x,c:x*x) as b:
            self.assertEqual(b.join(),(9,))

    @unittest.skipUnless(VM.exists(),"build native runtime first")
    def test_native_scope_and_unwind(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"p.vbc"
            for src,expected in ((SRC,EXPECTED),(THROW,"7\n42\n")):
                p.write_text(compile_source(src))
                result=subprocess.run([str(VM),"run",str(p),"--max-steps","100000000","--timeout-ms","2000"],capture_output=True,text=True,timeout=5)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertEqual(result.stdout,expected)
            p.write_text(compile_source(FAULT))
            result=subprocess.run([str(VM),"run",str(p)],capture_output=True,text=True,timeout=5)
            self.assertNotEqual(result.returncode,0)
            self.assertEqual(result.stdout,"7\n")
            p.write_text(compile_source(SRC))
            result=subprocess.run([str(VM),"run",str(p),"--sandbox","strict"],capture_output=True,text=True,timeout=5)
            # Strict sandbox is Linux-specific; skip if unavailable on host.
            if result.returncode and "unsupported" in result.stderr.lower():
                return
            if result.returncode and "unavailable" in result.stderr.lower():
                return
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(result.stdout,EXPECTED)

    @unittest.skipUnless(any((ROOT/"runtime/build").glob("libvanta_embed.*")),"build native embedding first")
    def test_embedding_parent_stack_lease(self):
        # The continuation and child each receive live stack slots from the
        # same cap. The parent's eight-item temporary cannot use the child's
        # reserved share; the next invocation restores all leased slots.
        source = """
        fn work(x:Int)->Int{return x;}
        fn overlap()->Int {
            var result=0;
            async xs = work([1]) {
                let big=[1,2,3,4,5,6,7,8];
                result=len(big);
            }
            return xs[0]+result;
        }
        fn sequence()->Int {
            let xs=await async work([1]);
            let big=[1,2,3,4,5,6,7,8];
            return xs[0]+len(big);
        }
        fn main(){}
        """
        with Program.compile(source) as p:
            self.assertEqual(p.invoke("sequence",limits=Limits(stack_items=12)).value,9)
            with self.assertRaises(EmbedError):
                p.invoke("overlap",limits=Limits(stack_items=12))
            self.assertEqual(p.invoke("overlap",limits=Limits(stack_items=20)).value,9)

    @unittest.skipUnless(VM.exists(),"build native runtime first")
    def test_native_verifier_linear_scope(self):
        worker="FUNC square 1 1 Int Int\nLOAD 0\nLOAD 0\nMUL\nRET\nEND\n"
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"p.vbc"
            for body in (
                "ASYNCEND\nPOP\nPUSHU\nRET",
                "PUSHI 1\nLIST 1\nASYNCBEGIN square\nPUSHU\nRET",
                "PUSHI 1\nLIST 1\nASYNCBEGIN square\nPUSHI 1\nLIST 1\nASYNCBEGIN square\nASYNCEND\nPOP\nPUSHU\nRET",
                "PUSHI 1\nLIST 1\nASYNCBEGIN square\nTRY 7\nENDTRY\nASYNCEND\nPOP\nPUSHU\nRET",
                "PUSHB 1\nJF 5\nPUSHI 1\nLIST 1\nASYNCBEGIN square\nASYNCEND\nPOP\nPUSHU\nRET",
                "PUSHI 1\nLIST 1\nASYNCBEGIN square\nASYNCEND\nPOP\nASYNCEND\nPOP\nPUSHU\nRET",
            ):
                with self.subTest(body=body):
                    p.write_text("VANTA-BC 3\n"+worker+"FUNC main 0 0 Unit\n"+body+"\nEND\nDONE\n")
                    result=subprocess.run([str(VM),"verify",str(p)],capture_output=True,timeout=5)
                    self.assertNotEqual(result.returncode,0)
            # The raw worker's hidden unreachable scope is still inspected.
            buried=worker.replace("RET\nEND","RET\nPUSHI 0\nLIST 1\nASYNCBEGIN square\nASYNCEND\nPOP\nPUSHI 0\nRET\nEND")
            p.write_text("VANTA-BC 3\n"+buried+"FUNC main 0 0 Unit\nPUSHI 1\nLIST 1\nASYNCBEGIN square\nASYNCEND\nPOP\nPUSHU\nRET\nEND\nDONE\n")
            self.assertNotEqual(subprocess.run([str(VM),"verify",str(p)],capture_output=True,timeout=5).returncode,0)

    @unittest.skipUnless(shutil.which("g++") or shutil.which("clang++"),"native compiler required")
    def test_aot_scope_and_unwind(self):
        with tempfile.TemporaryDirectory() as tmp:
            for i,(src,expected) in enumerate(((SRC,EXPECTED),(THROW,"7\n42\n"),(FAULT,"7\n"))):
                exe=build_native(src,Path(tmp)/f"aot-{i}")
                result=subprocess.run([str(exe)],capture_output=True,text=True,timeout=5)
                if src==FAULT:self.assertNotEqual(result.returncode,0)
                else:self.assertEqual(result.returncode,0,result.stderr)
                self.assertEqual(result.stdout,expected)

if __name__=="__main__":unittest.main()
