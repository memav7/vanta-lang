"""Cross-engine source-level P0 explicit scalar generics / local closures."""
from __future__ import annotations

import io
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from vanta.aot import build_native
from vanta.bytecode import compile_source
from vanta.lang import Native, VantaError, check, run

ROOT=Path(__file__).resolve().parents[1]
VM=ROOT/"runtime/build/vvm"
EXAMPLE=ROOT/"examples/p0_generics_closures.vanta"


class P0GenericsClosures(unittest.TestCase):
    def assert_cross_engine(self,src,expected):
        out=io.StringIO()
        run(src,output=out)
        self.assertEqual(out.getvalue(),expected)
        bytecode=compile_source(src)
        self.assertEqual(bytecode,compile_source(src))
        with tempfile.TemporaryDirectory() as tmp:
            directory=Path(tmp)
            artifact=directory/"check.vbc"
            artifact.write_text(bytecode,encoding="utf-8")
            vm=subprocess.run([str(VM),"run",str(artifact)],capture_output=True,text=True,timeout=15)
            self.assertEqual(vm.returncode,0,vm.stderr)
            self.assertEqual(vm.stdout,expected)
            native=build_native(src,directory/"native")
            output=subprocess.run([str(native)],capture_output=True,text=True,timeout=15)
            self.assertEqual(output.returncode,0,output.stderr)
            self.assertEqual(output.stdout,expected)

    @unittest.skipUnless(VM.exists() and (shutil.which("g++") or shutil.which("c++")),
                         "build native VVM and install C++ compiler for cross-engine tests")
    def test_example(self):
        self.assert_cross_engine(EXAMPLE.read_text(encoding="utf-8"),"42\n2.5\napproved\n15\n")

    @unittest.skipUnless(VM.exists() and (shutil.which("g++") or shutil.which("c++")),
                         "build native VVM and install C++ compiler for cross-engine tests")
    def test_cartesian_and_closures(self):
        self.assert_cross_engine("""
        fn select[T,U](x:T,y:U,ok:Bool)->Result[T,U] {
            if ok{return Ok(x);} return Err(y);
        }
        fn invert[T,U](x:T,y:U)->Result[U,T] {return select[U,T](y,x,true);}
        fn get[T,U](table:SortedMap[T,U],key:T)->Option[U] {return sortedMapFind(table,key);}
        fn make[T,U](a:List[T],b:List[U])->SortedMap[T,U] {return sortedMap(a,b);}
        fn captureGeneric[T](x:T)->T {
            let saved=fn()->T capture(x:T){return x;}; return saved();
        }
        fn main(){
            match invert[String,Int]("x",7){Ok(v){print(v);} Err(e){print(e);}}
            let t=make[Int,String]([1,2],["a","b"]);
            match get[Int,String](t,2){Some(v){print(v);} None{print("none");}}
            print(captureGeneric[Bool](true));
            var values:List[Int]=[1,2];
            let sum=fn(x:Int)->Int capture(values:List[Int]){return values[0]+x;};
            values=[100];
            print(sum(3));
            for n in [2,3]{
                let f=fn()->Int capture(n:Int){return n*2;}; print(f());
            }
            let x=1;
            let f=fn()->Int capture(x:Int){return x;};
            if true {let x=2; let f=fn()->Int capture(x:Int){return x;}; print(f());}
            print(f());
            let z=fn()->String capture(){return "zero";}; print(z());
        }""","7\nb\ntrue\n4\n4\n6\n2\n1\nzero\n")

    def test_specialization_count_and_limits(self):
        funcs=check("fn pick[T,U](x:T,y:U)->T{return x;}fn main(){}")
        self.assertEqual(len(funcs),17)
        self.assertIn("__v8_generic_pick_String_Bool",funcs)
        self.assertEqual(funcs["__v8_generic_pick_String_Bool"].params,(("x","String"),("y","Bool")))
        overflow="".join("fn f"+str(i)+"[T,U](x:T,y:U)->T{return x;}" for i in range(32))+"fn main(){}"
        with self.assertRaisesRegex(VantaError,"specialization function limit"):
            check(overflow)

    def test_generic_negative_cases(self):
        examples=(
            "fn f[T,U](a:T,b:U)->T{return a;}fn main(){print(f[Int](5,6));}",
            "fn f[T](a:T)->T{return a;}fn main(){print(f[Int,Int](5));}",
            "fn f[T,T](a:T)->T{return a;}fn main(){}",
            "fn f[T,U,V,W,X](a:T)->T{return a;}fn main(){}",
            "fn f[T,U](a:T,b:U)->T{return b;}fn main(){}",
            "fn f[T,U](a:T,b:U)->T{return a;}fn main(){print(f[Int,Unit](5,6));}",
            "fn f[T,U](a:T,b:U)->T{return a;}fn main(){print(f[Int,String](5,false));}",
            "fn f[T,U](a:T,b:U)->T{return a;}fn main(){print(f[Int,String,Bool](5,false));}",
        )
        for source in examples:
            with self.subTest(source=source),self.assertRaises(VantaError):
                check(source)
            with self.subTest(compiler=source),self.assertRaises(VantaError):
                compile_source(source)

    def test_closure_negative_cases(self):
        examples=(
            "fn main(){let c=fn()->Int capture(y:Int){return y;};print(c());}",
            "fn main(){let x=1;let c=fn()->Int capture(x:String){return 1;};print(c());}",
            "fn main(){let x=1;let c=fn()->Int capture(){return x;};print(c());}",
            "fn main(){let x=1;let c=fn()->Int capture(x:Int){x=2;return x;};print(c());}",
            "fn main(){let c=fn()->Int capture(){return 1;}; let escaped=c;}",
            "fn main(){let c=fn()->Int capture(){return 1;}; c=2;}",
            "fn main(){var c=fn()->Int capture(){return 1;};}",
            "fn main(){if true{let c=fn()->Int capture(){return 1;};} print(c());}",
            "fn main(){let c=fn()->Int capture(){return c();};print(c());}",
            "fn main(){let c=fn()->Int capture(){let d=fn()->Int capture(){return 1;};return d();}; print(c());}",
            "fn main(){let c=fn()->Int capture(){return 1;}; let c=2;}",
            "fn main(){let c=fn()->Int capture(){return 1;}; let d=fn()->Int capture(c:Int){return c;}; print(d());}",
            "fn main(){let c=fn()->Int capture(){return 1;};print(c(2));}",
            "fn main(){let x=untrusted(\"a\");let c=fn()->Int capture(x:UntrustedString){return 1;};print(c());}",
            "fn main(){let x=1;let c=fn(x:Int)->Int capture(x:Int){return x;};}",
        )
        for source in examples:
            with self.subTest(source=source),self.assertRaises(VantaError):
                check(source)
            with self.subTest(compiler=source),self.assertRaises(VantaError):
                compile_source(source)
        with self.assertRaisesRegex(VantaError,"native capability"):
            check("fn main(){let c=fn()->Int capture(){return 1;};}",{"c":Native((),"Int",lambda:2)})

if __name__=="__main__":
    unittest.main()
