from __future__ import annotations

import io
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from vanta.lang import run, check, VantaError
from vanta.bytecode import compile_source
from vanta.aot import build_native

ROOT=Path(__file__).resolve().parents[1]
EXAMPLE=ROOT/"examples/v08_structured.vanta"

def execute(src):
    out=io.StringIO()
    run(src,output=out)
    return out.getvalue()

class StructuredV8(unittest.TestCase):
    def test_nominal_cross_engine(self):
        src=EXAMPLE.read_text()
        expected="80\ntrue\napproved\n20\n1000\ntrue\n42\ntrue\n"
        self.assertEqual(execute(src),expected)
        bc=compile_source(src)
        self.assertEqual(bc,compile_source(src))
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"program.vbc"
            p.write_text(bc)
            vm=ROOT/"runtime/build/vvm"
            if not vm.exists():
                self.skipTest("build VM first")
            r=subprocess.run([str(vm),"run",str(p)],capture_output=True,text=True,timeout=10)
            self.assertEqual(r.returncode,0,r.stderr)
            self.assertEqual(r.stdout,expected)
            if shutil.which("g++") or shutil.which("c++"):
                p=build_native(src,Path(d)/"native")
                r=subprocess.run([str(p)],capture_output=True,text=True,timeout=10)
                self.assertEqual(r.returncode,0,r.stderr)
                self.assertEqual(r.stdout,expected)
    def test_record_nominal_identity_and_field_validation(self):
        prefix='record A { x:Int } record B { x:Int } fn f(a:A)->Int { return a.x; } '
        for body in ('print(f(B(1)));','let x:A=[1];','let x:A=A(true);','let x=A(1); print(x[0]);','let x=A(1); print(x.foo);','let x=A(1); print(x);','let x=A(1); print(len(x));','let x=A(1); print(x == A(1));','let x=A(1); let y:List[B]=[x];'):
            with self.subTest(body=body):
                with self.assertRaises(VantaError):
                    check(prefix+'fn main(){'+body+'}')
    def test_enum_exhaustiveness(self):
        prefix='enum E { A,B } enum F { A,B } '
        for body in ('let e=E.A; match e { E.A { print(1); } }',
                     'let e=E.A; match e { E.A { print(1); } E.A { print(2); } }',
                     'let e=E.A; match e { F.A { print(1); } E.B { print(2); } }',
                     'print(E.C);','print(E.A);','print(E.A==F.A);','let e:E=0;'):
            with self.subTest(body=body),self.assertRaises(VantaError):
                check(prefix+'fn main(){'+body+'}')
        self.assertEqual(execute(prefix+'fn main(){print(E.A==E.A); print(E.A!=E.B); match E.A { E.A {} E.B {} }}'),'true\ntrue\n')
    def test_enum_and_result_return_scope(self):
        src='''enum E { One }
        fn one(e:E)->Int { match e { E.One { return 1; } } }
        fn res(r:Result[Int,Int])->Int {
            let v=7;
            match r { Err(v) {return v;} Ok(v) {return v+1;} }
        }
        fn main() { print(one(E.One)); print(res(Ok(4))); print(res(Err(3))); }'''
        self.assertEqual(execute(src),"1\n5\n3\n")
        compile_source(src)
        with self.assertRaises(VantaError):
            check('enum E{One} fn main(){match E.One {E.One {let a=1;}} print(a);}')
    def test_result_type_and_map_miss(self):
        src='''fn main() {
            let m:Map[Int,Int]=mapInts([1,5]);
            print(mapContains(m,0));
            let r=mapGet(m,100);
            print(isOk(r));
            match r {Ok(v){print(v);} Err(k){print(k);}}
        }'''
        self.assertEqual(execute(src),"false\nfalse\n100\n")
        for body in ('let r:Result[Int,Int]=[1,2];','let m:Map[Int,Int]=setInts([1]);','let m=mapInts([1,2]); print(mapContains([1,2],1));','let r=Ok(4); match r {Ok(v){print(v);}}','let a:Result[String,Int]=Ok(1);'):
            with self.subTest(body=body),self.assertRaises(VantaError):
                check("fn main(){"+body+"}")
    def test_collection_constructor_reject_malformed(self):
        for e in ('mapInts([1])','mapInts([1,2,1,3])','setInts([1,1])'):
            with self.subTest(e=e),self.assertRaises(VantaError):
                execute("fn main(){let m="+e+";}")
    def test_generic_specialization_and_signed_boundary(self):
        src="fn id[T](x:T)->T{return x;} fn wrap[T](x:T)->T{return id[T](x);} fn main(){print(wrap[Int](4)); print(wrap[Bool](true));}"
        self.assertEqual(execute(src),"4\ntrue\n")
        for text in ('fn id[T](x:T)->T{return x;} fn main(){print(id[Int](false));}',
                     'fn id[T](x:T)->T{return x;} fn main(){print(id[Unit]("bad"));}',
                     'fn id[T](x:T)->T{return x;} fn main(){print(id([]));}',
                     'fn id[T](x:T)->T{return x+1;} fn main(){}',
                     'fn id[T](x:List[Option[List[T]]])->Int{return len(x);} fn main(){}'):
            with self.subTest(text=text),self.assertRaises(VantaError):
                check(text)
        funcs=check("enum E{A,B} fn get()->E{return E.A;} fn main(){print(get()==E.A);}")
        self.assertNotIn("get",funcs)
        self.assertIn("__v8_internal_get",funcs)
        with self.assertRaises(VantaError):
            check("enum E{A,B} fn main()->E{return E.A;}")

    def test_reserved_and_bad_shapes(self):
        for src in ('fn __v8_Ok(v:Int)->Int{return v;} fn main(){}',
                    'record X{x:UnsupportedType} fn main(){}',
                    'record Int {x:Int} fn main(){}',
                    'record X{x:Int,x:Bool} fn main(){}',
                    'enum E{} fn main(){}',
                    'fn main(){let t=(1,true);}',
                    'fn main(){let t=(1,2,3);}',
                    'record Ok{x:Int} fn main(){}'):
            with self.subTest(src=src),self.assertRaises(VantaError):
                check(src)
        self.assertEqual(execute('record bool{x:Bool} fn main(){print(bool(true).x); }'),"true\n")

if __name__=="__main__":
    unittest.main()
