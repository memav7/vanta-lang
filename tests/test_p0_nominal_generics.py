import io
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from vanta.lang import run, check, VantaError
from vanta.bytecode import compile_source
from vanta.aot import build_native

SOURCE = """
record Person { age:Int }
constraint Data = [Int,Person];
constraint Rows = [List[Person],List[List[Int]]];
record Box[T:Data] { value:T }
record Envelope[T:Data] { box:Box[T] }
fn unbox[T:Data](a:Box[T])->T {return a.value;}
fn identity[T:Rows](x:T)->T {return x;}
fn scalar[T](x:T)->T {return x;}
fn main(){
 let p=Box[Person](Person(7));
 print(unbox(p).age);
 print(unbox(Box[Int](42)));
 print(identity([Person(9)])[0].age);
 print(identity[List[List[Int]]]([[5]])[0][0]);
 let e:Envelope[Int]=Envelope[Int](Box[Int](3));
 print(e.box.value);
 print(scalar(6));
}
"""
EXPECTED="7\n42\n9\n5\n3\n6\n"
VM=Path(__file__).resolve().parents[1]/"runtime/build/vvm"

class NominalGenerics(unittest.TestCase):
    def test_ast_and_deterministic_bytecode(self):
        out=io.StringIO()
        run(SOURCE,output=out)
        self.assertEqual(out.getvalue(),EXPECTED)
        self.assertEqual(compile_source(SOURCE),compile_source(SOURCE))

    @unittest.skipUnless(VM.exists() and shutil.which("g++"),"native tools required")
    def test_vm_aot(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"example.vbc"
            p.write_text(compile_source(SOURCE))
            for cmd in ([str(VM),"run",str(p)],[str(build_native(SOURCE,Path(tmp)/"native"))]):
                proc=subprocess.run(cmd,capture_output=True,text=True,timeout=30)
                self.assertEqual(proc.returncode,0,proc.stderr)
                self.assertEqual(proc.stdout,EXPECTED)

    def test_rejections(self):
        sources=[
            "constraint C=[Int,Int];fn main(){}",
            "constraint C=[Unknown];fn main(){}",
            "constraint C=[UntrustedString];fn main(){}",
            "constraint C=[Int,String]; record Box[T:C]{value:T} fn main(){let x=Box[Bool](true);}",
            "fn f[T](xs:List[T])->Int{return 1;}fn main(){print(f([]));}",
            "fn f[T](x:T,y:T)->T{return x;}fn main(){print(f(1,true));}",
            "constraint C=[Int,String];record Box[T:C]{x:T}fn main(){let b:Box[Int]=Box[String](\"x\");}",
        ]
        for source in sources:
            with self.subTest(source=source),self.assertRaises(VantaError):check(source)
