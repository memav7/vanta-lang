"""Bounded generic enum layouts and contextual inference, all source engines."""
import io
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from vanta.lang import check, run, VantaError
from vanta.bytecode import compile_source
from vanta.aot import build_native

VM=Path(__file__).resolve().parents[1]/"runtime/build/vvm"
SRC="""
record Person { age:Int }
constraint Data=[Int,Person];
enum Choice[T:Data,U] { Value(T), Error(U), Empty }
fn choose[T:Data,U](x:T,y:U)->Choice[T,U] {
    return Choice[T,U].Value(x);
}
fn empty[T:Data,U]()->Choice[T,U] {return Choice[T,U].Empty;}
fn id[T](x:T)->T{return x;}
fn typed()->Choice[Int,Bool]{return empty();}
fn main(){
    let c=choose(Person(id(40+2)),false);
    match c {
      Choice[Person,Bool].Value(v){print(id(v.age));}
      Choice[Person,Bool].Error(e){print(e);}
      Choice[Person,Bool].Empty{print(0);}
    }
    let d:Choice[Int,String]=empty();
    match d {
      Choice[Int,String].Value(v){print(v);}
      Choice[Int,String].Error(e){print(e);}
      Choice[Int,String].Empty{print("empty");}
    }
    match typed(){
      Choice[Int,Bool].Value(v){print(v);}
      Choice[Int,Bool].Error(e){print(e);}
      Choice[Int,Bool].Empty{print(id(id([8][0])));}
    }
}
"""
EXPECTED="42\nempty\n8\n"

class GenericEnums(unittest.TestCase):
    def test_ast_and_compile_determinism(self):
        out=io.StringIO()
        run(SRC,output=out)
        self.assertEqual(out.getvalue(),EXPECTED)
        self.assertEqual(compile_source(SRC),compile_source(SRC))

    @unittest.skipUnless(VM.exists() and shutil.which("g++"),"native tools required")
    def test_vm_and_aot(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"enum.vbc"
            p.write_text(compile_source(SRC))
            native=build_native(SRC,Path(tmp)/"enum")
            for cmd in ([str(VM),"run",str(p)],[str(native)]):
                proc=subprocess.run(cmd,capture_output=True,text=True,timeout=30)
                self.assertEqual(proc.returncode,0,proc.stderr)
                self.assertEqual(proc.stdout,EXPECTED)

    def test_nominal_and_bounded_rejections(self):
        bad=[
          'enum E[T:Numeric]{A(T)} fn main(){let x=E[String].A("s");}',
          'enum E[T]{A(T)} fn main(){let x=E[Int].A(true);}',
          'enum E[T]{A(T)} fn main(){let x:E[Bool]=E[Int].A(1);}',
          'enum E[T]{A(T),B} fn main(){match E[Int].A(1){E[Int].A(v){print(v);}}}',
          'enum E[T]{A(T),B} fn main(){match E[Int].A(1){E[Bool].A(v){print(v);} E[Int].B{print(1);}}}',
          'enum E[T]{A(List[T])} fn main(){}',
          'enum E[T,U,V]{A(T)} fn main(){}',
          'enum E[T]{A(T),B} fn f[T]()->E[T]{return E[T].B;} fn main(){let x=f();}',
        ]
        for source in bad:
            with self.subTest(source=source),self.assertRaises(VantaError):check(source)

if __name__=="__main__":unittest.main()
