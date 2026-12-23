from __future__ import annotations
import io, shutil, subprocess, tempfile, unittest
from pathlib import Path
from vanta.lang import run,check,VantaError
from vanta.bytecode import compile_source
from vanta.aot import build_native

ROOT=Path(__file__).resolve().parents[1]
VM=ROOT/"runtime/build/vvm"
EXAMPLE=ROOT/"examples/v10_structured.vanta"

class StructuredV10(unittest.TestCase):
    @staticmethod
    def execute(src):
        out=io.StringIO();run(src,output=out);return out.getvalue()

    def test_rich_records_enums_and_result_cross_engine(self):
        src=EXAMPLE.read_text()
        expected="low\n0.875\ntrue\n7\nvalid amount\n101\nimmutable\n2.5\n"
        self.assertEqual(self.execute(src),expected)
        bytecode=compile_source(src)
        self.assertEqual(bytecode,compile_source(src))
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"p.vbc";p.write_text(bytecode)
            if VM.exists():
                out=subprocess.run([str(VM),"run",str(p)],capture_output=True,text=True,timeout=10)
                self.assertEqual(out.returncode,0,out.stderr)
                self.assertEqual(out.stdout,expected)
            if shutil.which("g++") or shutil.which("c++"):
                exe=build_native(src,Path(d)/"native")
                out=subprocess.run([str(exe)],capture_output=True,text=True,timeout=10)
                self.assertEqual(out.returncode,0,out.stderr)
                self.assertEqual(out.stdout,expected)

    def test_unicode_fields_and_nominal_types(self):
        self.assertEqual(self.execute('record X{t:String} fn main(){let a=X("世界🌱"); print(a.t); print(len(a.t));}'),"世界🌱\n3\n")
        for src in (
          'record X{next:X} fn main(){}',
          'record X{y:Y} record Y{x:X} fn main(){}',
          'record X{bad:UntrustedString} fn main(){}',
          'record X{v:Float} fn main(){let r=X(1);}',
          'record X{v:String} fn main(){let r=X("a"); print(r[0]);}',
          'record X{v:String} record Y{v:String} fn f(x:X){} fn main(){f(Y("a"));}',
          'fn main(){let r:RecordValue=__v8_recEmpty();}',
          'fn f(x:RecordValue){} fn main(){}',
          'record X{password:String} fn main(){let a=X("secret");}',
        ):
            with self.subTest(src=src),self.assertRaises(VantaError):check(src)

    def test_payload_enum_checks(self):
        base='enum E{A(Int), B, C(String)} enum F{A(Int)} '
        self.assertEqual(self.execute(base+'fn main(){match E.B { E.A(v){print(v);} E.B{print("b");} E.C(v){print(v);} }}'),"b\n")
        for body in ('let x=E.A;', 'let x=E.A("bad");', 'let x=E.B(2);',
                     'let x=E.A(1); print(x==E.A(1));',
                     'match E.A(1){E.A(v){} E.B{}}',
                     'match E.A(1){E.A{} E.B{} E.C(v){}}',
                     'match E.A(1){F.A(v){} E.B{} E.C(v){}}'):
            with self.subTest(body=body),self.assertRaises(VantaError):check(base+'fn main(){'+body+'}')

    def test_result_propagation_and_fatal_error(self):
        src='''fn f(x:Bool)->Result[Float,String]{ if x{return Ok(2.5);} return Err("bad");}
            fn g(x:Bool)->Result[Float,String]{ let y=f(x)?; return Ok(y*2.0);}
            fn main(){match g(false){Ok(v){print(v);} Err(e){print(e);}}
              match g(true){Err(e){print(e);} Ok(v){print(v);}}}'''
        self.assertEqual(self.execute(src),"bad\n5.0\n")
        compile_source(src)
        for src in (
            "fn f()->Result[Int,Int]{return Ok(1);} fn main(){let x=f()?;}",
            "fn f()->Result[Int,Int]{return Ok(1);} fn g()->Result[Int,Int]{return Ok(f()?);} fn main(){}",
            "fn f()->Result[Int,Int]{return Ok(1);} fn g()->Result[String,String]{let x=f()?; return Ok(\"ok\");} fn main(){}",
            "fn main(){let x:Result[String,Int]=Ok(1);}",
        ):
            with self.subTest(src=src),self.assertRaises(VantaError):check(src)
        # Fatal arithmetic fault is not a recoverable Result.
        with self.assertRaisesRegex(VantaError,"division by zero"):
            self.execute("fn f()->Result[Float,Int]{return Ok(1.0/0.0);} fn main(){let x=f();}")

    def test_dynamic_collection_domain_diagnostics(self):
        for value,constructor,message in (
            ("[1]","mapInts","map requires key/value pairs"),
            ("[1,2,1,3]","mapInts","map contains duplicate key"),
            ("[1,1]","setInts","set contains duplicate value"),
        ):
            src=f"fn main(){{let xs={value}; let result={constructor}(xs);}}"
            with self.subTest(value=value),self.assertRaisesRegex(VantaError,message):
                self.execute(src)

if __name__=="__main__":unittest.main()
