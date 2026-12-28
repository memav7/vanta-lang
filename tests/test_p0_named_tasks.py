"""Named lexical CPU tasks, matching joins, and continuation-local lifetime."""
import io
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from vanta.lang import VantaError, RuntimeError, check, run
from vanta.bytecode import compile_source
from vanta.aot import build_native
from vanta.embed import Program, Limits, EmbedError

ROOT=Path(__file__).resolve().parents[1]
VM=ROOT/"runtime/build/vvm"
SRC="""
fn square(x:Int)->Int{return x*x;}
fn first[T](xs:List[T])->T{return xs[0];}
fn main(){
  var src=[1,2,3];
  spawn job=square(src);
  src=[5];
  let parent=7;
  let result=await job;
  print(parent+result[0]);
  print(result);
  spawn job=square(src);
  let again=await job;
  print(again);
  for i in [1,2] {
    spawn loopJob=square([i]);
    let inside=i+10;
    let loopResult=await loopJob;
    print(inside+loopResult[0]);
  }
  if true {
    spawn branch=square([]);
    let empty=await branch;
    print(len(empty));
  }
  spawn closureJob=square([3]);
  let callback:Fn[Int]=fn()->Int capture(parent:Int){return parent;};
  let values=await closureJob;
  print(first(values));
  print(callback());
}
"""
EXPECTED="8\n[1, 4, 9]\n[25]\n12\n16\n0\n9\n7\n"
UNWIND="""
fn square(x:Int)->Int{return x*x;}
fn interrupted(){
  spawn job=square([1,2,3]);
  print(7);
  throw 42;
  let ignored=await job;
}
fn main(){
  try {interrupted();} catch(e:Int) {print(e);}
  spawn again=square([4]);
  let result=await again;
  print(result);
}
"""
FAULT="""
fn fail(x:Int)->Int{throw 42;return x;}
fn main(){
  spawn job=fail([5]);
  print(7);
  let ignored=await job;
  print(ignored);
}
"""

class NamedTasks(unittest.TestCase):
    def test_ast_snapshot_scope_lifetime_and_reuse(self):
        out=io.StringIO()
        run(SRC,output=out)
        self.assertEqual(out.getvalue(),EXPECTED)
        out=io.StringIO()
        run(UNWIND,output=out)
        self.assertEqual(out.getvalue(),"7\n42\n[16]\n")

    def test_fault_no_partial_result(self):
        out=io.StringIO()
        with self.assertRaisesRegex(RuntimeError,"async task failed"):
            run(FAULT,output=out)
        self.assertEqual(out.getvalue(),"7\n")

    def test_linear_lifetime_rejections(self):
        prefix="fn square(x:Int)->Int{return x*x;} "
        for body in (
            "spawn h=square([1]);",
            "let a=await h;",
            "spawn h=square([1]);let a=await missing;",
            "spawn h=square([1]);let a=await h;let b=await h;",
            "spawn h=square([1]);spawn q=square([2]);let a=await h;let b=await q;",
            "spawn h=square([1]);if true {let a=await h;}let b=await h;",
            "if true {spawn h=square([1]);}let a=await h;",
            "spawn h=square([1]);return;let a=await h;",
            "let h=1;spawn h=square([1]);let a=await h;",
            "spawn h=square([1]);print(h);let a=await h;",
            "spawn h=square([1]);h=1;let a=await h;",
            "spawn h=square([1]);let h=1;let a=await h;",
            "spawn h=square([1]);for h in [1]{}let a=await h;",
            "spawn h=square([1]);match Some(2){Some(h){}None{}}let a=await h;",
            "let h=fn()->Int capture(){return 3;};spawn h=square([1]);let a=await h;",
            "spawn h=square([1]);let h=fn()->Int capture(){return 3;};let a=await h;",
            "spawn h=square([1]);if true {let h=fn()->Int capture(){return 3;};}let a=await h;",
            "spawn h=square([1]);print(square(h));let a=await h;",
            "spawn h=square([1]);try {print(1);}catch(e:Int){}let a=await h;",
            "try {spawn h=square([1]);let a=await h;}catch(e:Int){}",
            "spawn h=square([1]);print(await async square([2]));let a=await h;",
            "spawn h=square([1]);async q=square([2]){}let a=await h;",
            "spawn h=square([1]) let a=await h;",
            "spawn h=square([1]);var a=await h;",
            "spawn h=square([1]);let a=await h[0];",
        ):
            with self.subTest(body=body),self.assertRaises(VantaError):
                check(prefix+"fn main(){"+body+"}")
        for s in (
            "fn bad(x:Int)->Int {print(x);return x;} fn main(){spawn h=bad([1]);let a=await h;}",
            prefix+"fn bad(x:Int)->Int {spawn h=square([1]);let a=await h;return x;} fn main(){spawn q=bad([1]);let a=await q;}",
        ):
            with self.assertRaises(VantaError):check(s)

    def test_vbc_uses_existing_linear_async_verifier(self):
        code=compile_source(SRC)
        self.assertIn("ASYNCBEGIN square",code)
        self.assertEqual(code.count("ASYNCBEGIN "),code.count("ASYNCEND"))
        self.assertNotIn("ASYNC_SPAWN",code)

    @unittest.skipUnless(VM.exists(),"build native runtime")
    def test_stack_vm(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/"named.vbc"
            for src,expected,ok in ((SRC,EXPECTED,True),(UNWIND,"7\n42\n[16]\n",True),(FAULT,"7\n",False)):
                p.write_text(compile_source(src))
                r=subprocess.run([str(VM),"run",str(p),"--timeout-ms","2000"],capture_output=True,text=True,timeout=5)
                self.assertEqual(r.returncode==0,ok,r.stderr)
                self.assertEqual(r.stdout,expected)

    @unittest.skipUnless(any((ROOT/"runtime/build").glob("libvanta_embed.*")),"build embedding")
    def test_embedding_overlap_leases(self):
        src="""
        fn work(x:Int)->Int{return x;}
        fn overlap()->Int{
          spawn h=work([1]);
          let big=[1,2,3,4,5,6,7,8];
          let rows=await h;
          return rows[0]+len(big);
        }
        fn main(){}
        """
        with Program.compile(src) as p:
            with self.assertRaises(EmbedError):
                p.invoke("overlap",limits=Limits(stack_items=12))
            self.assertEqual(p.invoke("overlap",limits=Limits(stack_items=20)).value,9)

    @unittest.skipUnless(shutil.which("g++") or shutil.which("clang++"),"native compiler required")
    def test_aot(self):
        with tempfile.TemporaryDirectory() as td:
            for i,(src,expected,ok) in enumerate(((SRC,EXPECTED,True),(UNWIND,"7\n42\n[16]\n",True),(FAULT,"7\n",False))):
                exe=build_native(src,Path(td)/f"named-{i}")
                r=subprocess.run([str(exe)],capture_output=True,text=True,timeout=5)
                self.assertEqual(r.returncode==0,ok,r.stderr)
                self.assertEqual(r.stdout,expected)

if __name__=="__main__":unittest.main()
