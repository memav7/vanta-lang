"""Bounded composable generics, structural field constraints and nominal safety."""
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
record Person{age:Int}
record Employee{name:String,age:Int}
record Unrelated{age:String}
constraint Aged=fields{age:Int};
constraint Whole=[Int];
constraint TextOnly=[String];
constraint NumText=any(Numeric,TextOnly);
constraint Numbers=all(NumText,Numeric);
fn age[Item:Aged](x:Item)->Int{return x.age;}
fn identity[Item:NumText](x:Item)->Item{return x;}
fn pick[Key:Whole,Value:TextOnly,Third:Numbers,Fourth:Numbers](k:Key,v:Value,a:Third,b:Fourth)->Key{return k;}
record Quad[One:Whole,Two:TextOnly,Three:Numbers,Four:Numbers]{a:One,b:Two,c:Three,d:Four}
enum Trip[One:Whole,Two:TextOnly,Three:Numbers]{A(One),B(Two),C(Three)}
fn main(){
 print(age(Person(42)));
 print(age(Employee("n",7)));
 print(identity("hello"));
 print(pick[Int,String,Int,Float](8,"v",1,2.5));
 let q:Quad[Int,String,Int,Float]=Quad[Int,String,Int,Float](1,"x",9,2.5);
 print(q.c);
 match Trip[Int,String,Float].C(4.5){
  Trip[Int,String,Float].A(a){print(a);}
  Trip[Int,String,Float].B(b){print(b);}
  Trip[Int,String,Float].C(c){print(c);}
 }
}
"""
EXPECTED="42\n7\nhello\n8\n9\n4.5\n"
class StructuralConstraints(unittest.TestCase):
    def test_ast_and_deterministic_compile(self):
        out=io.StringIO();run(SRC,output=out);self.assertEqual(out.getvalue(),EXPECTED)
        self.assertEqual(compile_source(SRC),compile_source(SRC))
    @unittest.skipUnless(VM.exists() and shutil.which("g++"),"native tools required")
    def test_vm_aot(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"module.vbc";p.write_text(compile_source(SRC))
            native=build_native(SRC,Path(tmp)/"module")
            for cmd in ([str(VM),"run",str(p)],[str(native)]):
                out=subprocess.run(cmd,capture_output=True,text=True,timeout=40)
                self.assertEqual(out.returncode,0,out.stderr);self.assertEqual(out.stdout,EXPECTED)
    def test_invalid_domains_and_parameters(self):
        cases=[
            "record Person{age:Int} constraint Bad=fields{age:String}; fn main(){}",
            "record Person{age:Int} constraint Bad=fields{age:Int,age:Int}; fn main(){}",
            "constraint Bad=all(Numeric,Equatable,Unknown);fn main(){}",
            "constraint Str=[String];constraint Empty=all(Numeric,Str);fn main(){}",
            "fn f[Item,Item](x:Item)->Item{return x;}fn main(){}",
            "fn f[Int](x:Int)->Int{return x;}fn main(){}",
            "fn f[A,B,C,D,E](x:A)->A{return x;}fn main(){}",
            "record Box[Box]{value:Box}fn main(){}",
            "record P{age:Int} record Q{age:String} constraint Aged=fields{age:Int};fn f[Item:Aged](x:Item)->Int{return x.age;}fn main(){print(f(Q(\"x\")));}",
            "fn f[A,B,C,D](x:A)->A{return x;}fn g[A,B,C,D](x:A)->A{return x;}fn main(){}",
        ]
        for source in cases:
            with self.subTest(source=source),self.assertRaises(VantaError):check(source)
if __name__=="__main__":unittest.main()
