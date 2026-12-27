import io
import pathlib
import subprocess
import tempfile
import unittest
from vanta import lang
from vanta.bytecode import compile_source
from vanta.aot import build_native
from vanta.embed import Program, Limits, EmbedError

ROOT=pathlib.Path(__file__).resolve().parents[1]
SRC="""
fn bad(code:Int)->Int {throw code;}
fn normal()->Int {
  var count=1;
  try {count=2;return count;} finally {count=3;print(count);}
}
fn nested()->Int {
  var n=5;
  try {
    try {let partial=10+bad(8);return partial;}
    catch(code:Int){print(code);throw code+1;}
    finally {print(n);}
  } catch(code:Int){return code;}
}
fn override()->Int {
  try {return bad(15);} finally {return 19;}
}
fn scoped()->Int {
  let n=7;
  try {let n=100;return n;} finally {print(n);}
}
fn main(){
  print(normal());print(nested());print(override());print(scoped());
  try {print(5);} finally {print(6);}
}
"""
EXPECTED="3\n2\n8\n5\n9\n19\n7\n100\n5\n6\n"

class ExceptionParity(unittest.TestCase):
    def engines(self, source):
        output=io.StringIO()
        lang.run(source,output=output)
        with tempfile.TemporaryDirectory() as d:
            path=pathlib.Path(d)/"p.vbc";path.write_text(compile_source(source))
            vm=subprocess.run([str(ROOT/"runtime/build/vvm"),"run",str(path)],capture_output=True,text=True,check=True)
            native=pathlib.Path(d)/"p";build_native(source,native)
            aot=subprocess.run([str(native)],capture_output=True,text=True,check=True)
            return output.getvalue(),vm.stdout,aot.stdout

    def test_nested_catch_finally_return(self):
        self.assertEqual(self.engines(SRC),(EXPECTED,)*3)

    def test_example(self):
        expected="decision complete\n1\n42\ndecision complete\n0\n"
        self.assertEqual(self.engines((ROOT/"examples/p0_exceptions.vanta").read_text()),(expected,)*3)

    def test_fatal_trap_cannot_be_caught_or_cleaned(self):
        source="""fn main(){
            try {print(9223372036854775807+1);}
            catch(code:Int){print(code);}
            finally{print("cleanup must not run");}
        }"""
        out=io.StringIO()
        with self.assertRaisesRegex(lang.RuntimeError,"overflow"):lang.run(source,output=out)
        self.assertEqual(out.getvalue(),"")
        with tempfile.TemporaryDirectory() as d:
            path=pathlib.Path(d)/"p.vbc";path.write_text(compile_source(source))
            vm=subprocess.run([str(ROOT/"runtime/build/vvm"),"run",str(path)],capture_output=True,text=True)
            native=pathlib.Path(d)/"p";build_native(source,native)
            aot=subprocess.run([str(native)],capture_output=True,text=True)
            for result in (vm,aot):
                self.assertNotEqual(result.returncode,0)
                self.assertEqual(result.stdout,"")
                self.assertIn("overflow",result.stderr)

    def test_budget_and_uncaught(self):
        s="""fn hot()->Int{try{while true {}}catch(code:Int){return code;}finally{print(100);}return 0;}fn main(){}"""
        with Program(compile_source(s).encode()) as vm:
            with self.assertRaises(EmbedError):vm.invoke("hot",limits=Limits(steps=80))
        out=io.StringIO()
        with self.assertRaisesRegex(lang.RuntimeError,"uncaught guest exception"):
            lang.run("fn main(){throw 777;}",output=out)
        self.assertEqual(out.getvalue(),"")

    def test_handler_depth_limit(self):
        def source(n):
            return "fn main(){"+"try{"*n+"print(1);"+"}finally{}"*n+"}"
        lang.check(source(32))
        with self.assertRaisesRegex(lang.TypeError,"handler depth"):
            lang.check(source(33))

    def test_invalid_types(self):
        for s in ('fn main(){throw "secret";}','fn main(){try{}catch(code:Bool){}}',
                  'fn main(){try{}catch(code:Int){code=1;}}'):
            with self.subTest(s=s),self.assertRaises(lang.VantaError):lang.check(s)

if __name__=="__main__":unittest.main()
