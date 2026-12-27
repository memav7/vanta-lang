"""Explicit first-class closures, constraints and nested structured values."""
from __future__ import annotations
import io
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from vanta.aot import build_native
from vanta.bytecode import compile_source
from vanta.lang import VantaError, check, run

ROOT=Path(__file__).resolve().parents[1]
VM=ROOT/"runtime/build/vvm"

class FunctionValues(unittest.TestCase):
    def cross(self,source,expected):
        out=io.StringIO()
        run(source,output=out)
        self.assertEqual(out.getvalue(),expected)
        artifact=compile_source(source)
        self.assertEqual(artifact,compile_source(source))
        # Source checks and deterministic bytecode are always run.
        if not VM.exists():
            self.skipTest("build native VM for parity")
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)
            code=path/"test.vbc";code.write_text(artifact)
            result=subprocess.run([str(VM),"run",str(code)],capture_output=True,text=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(result.stdout,expected)
            if not (shutil.which("g++") or shutil.which("c++")):
                self.skipTest("install C++ compiler for AOT parity")
            native=build_native(source,path/"aot")
            result=subprocess.run([str(native)],capture_output=True,text=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(result.stdout,expected)

    def test_example(self):
        self.cross((ROOT/"examples/p0_function_values.vanta").read_text(),"21\n20\n42\ntrue\ntrue\n9\n7\n3.5\n")

    def test_distinct_sites_capture_and_lifetimes(self):
        self.cross("""
        fn choose(flag:Bool, n:Int)->Fn[Int]{
            if flag {let a:Fn[Int]=fn()->Int capture(n:Int){return n;};return a;}
            else {let b:Fn[Int]=fn()->Int capture(n:Int){return n*2;};return b;}
        }
        fn higher(f:Fn[Int])->Fn[Int]{
            let g:Fn[Int]=fn()->Int capture(f:Fn[Int]){
                let local:Fn[Int]=fn()->Int capture(f:Fn[Int]){return f()+1;};
                return local();
            };
            return g;
        }
        fn main(){
            var n=4;let a=choose(true,n);n=99;let b=choose(false,3);
            let copy=a;let nested:List[List[Fn[Int]]]=[[copy,b],[],[higher(b)]];
            for row in nested{for f in row {print(f());}}
        }""","4\n6\n7\n")

    def test_generic_constraints_and_nested_option(self):
        self.cross("""
        fn max[T:Ordered](a:T,b:T)->T{if a>b{return a;}return b;}
        fn pass[T:Numeric,U:Scalar](a:T,b:U)->Result[T,U]{return Ok(a+a);}
        fn lenOpt[T](x:List[Option[T]])->Int{return len(x);}
        record Row{n:Int}
        fn main(){
            print(max[String]("a","b"));
            match pass[Int,String](3,"err"){Ok(n){print(n);}Err(e){print(e);}}
            print(lenOpt[Int]([Some(2),None()]));
            let x:Option[Row]=Some(Row(5));match x{Some(r){print(r.n);}None{print(0);}}
        }""","b\n6\n2\n5\n")

    def test_constrained_specialization_counts(self):
        funcs=check("fn a[T:Numeric,U:Ordered](x:T,y:U)->T{return x+x;}fn main(){}")
        self.assertEqual(len(funcs),7)
        self.assertIn("__v8_generic_a_Int_String",funcs)
        self.assertNotIn("__v8_generic_a_Bool_Int",funcs)

    def test_rejections(self):
        cases=(
            "fn f[T:Numeric](x:T)->T{return x;}fn main(){print(f[Bool](true));}",
            "fn f[T:Other](x:T)->T{return x;}fn main(){}",
            "fn main(){let f:Fn[Int,Int]=fn(x:String)->Int capture(){return 1;};}",
            "fn main(){let f:Fn[Int]=fn()->Int capture(){return 1;};print(f);}",
            "fn main(){let f:Fn[Int]=fn()->Int capture(){return 1;};f=1;}",
            "fn main(){let x=untrusted(\"a\");let f:Fn[Int]=fn()->Int capture(x:UntrustedString){return 1;};}",
            "fn bad(f:Fn[UntrustedString,Int])->Int{return 1;}fn main(){}",
            "fn main(){let f:Fn[Int]=fn()->Int capture(){return 1;};print(f(1));}",
            "record A{v:Int} record B{v:Int} fn main(){let xs:List[A]=[B(2)];}",
            "fn main(){let m:SortedMap[Int,UntrustedString]=sortedMap([1],[untrusted(\"a\")]);}",
            "record A{m:SortedMap[Int,A]} fn main(){}",
            "record A{m:Option[A]} fn main(){}",
        )
        for src in cases:
            with self.subTest(src=src),self.assertRaises(VantaError):check(src)
            with self.subTest(compiler=src),self.assertRaises(VantaError):compile_source(src)

if __name__=="__main__":
    unittest.main()
