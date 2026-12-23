"""Cross-engine regression tests for nominal, immutable scalar collections."""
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
VM=ROOT/"runtime/build/vvm"

class RC3Collections(unittest.TestCase):
    def execute(self,src,steps=100000):
        out=io.StringIO()
        run(src,output=out,max_steps=steps)
        return out.getvalue()

    def cross_engine(self,src,expected):
        self.assertEqual(self.execute(src),expected)
        bytecode=compile_source(src)
        self.assertEqual(bytecode,compile_source(src))
        with tempfile.TemporaryDirectory() as d:
            if VM.exists():
                p=Path(d)/"code.vbc";p.write_text(bytecode)
                proc=subprocess.run([str(VM),"run",str(p)],capture_output=True,text=True,timeout=10)
                self.assertEqual(proc.returncode,0,proc.stderr)
                self.assertEqual(proc.stdout,expected)
            if shutil.which("g++") or shutil.which("c++"):
                p=build_native(src,Path(d)/"native")
                proc=subprocess.run([str(p)],capture_output=True,text=True,timeout=10)
                self.assertEqual(proc.returncode,0,proc.stderr)
                self.assertEqual(proc.stdout,expected)

    def test_example(self):
        self.cross_engine((ROOT/"examples/rc3_collections.vanta").read_text(),
                          "pending\nabsent\ntrue\ntrue\nfalse\nhttps\nport unavailable\n")

    def test_scalar_list_and_collection_types(self):
        self.cross_engine('''
        fn f(x:Bool)->Option[Int]{if x{return Some(1);}return None();}
        fn opt(x:Bool)->Option[Float]{let n=f(x)?; return Some(n*1.5);}
        fn legacy(x:Bool)->Result[Int,Int]{if x{return Ok(2);}return Err(7);}
        fn richer(x:Bool)->Result[String,Int]{let n=legacy(x)?;return Ok("ok");}
        fn toLegacy(x:Bool)->Result[Int,Int]{let v=richer(x)?;return Ok(4);}
        fn main(){
            let empty:SortedMap[String,Float]=sortedMap([],[]);
            print(isSome(sortedMapFind(empty,"x")));
            let boolMap=sortedMap([false,true],[2.0,3.0]);
            match sortedMapFind(boolMap,false){Some(v){print(v);}None{print("bad");}}
            let values=sortedMap(["a","𐀀","🌱"],[false,true,false]);
            match sortedMapFind(values,"𐀀"){Some(v){print(v);}None{print("bad");}}
            let floats=sortedSet([-1.0,0.0,3.5]);
            print(sortedSetContains(floats,3.5));
            print(sortedSetContains(floats,2.0));
            let bs=[true,false];for x in bs{print(x);}
            let ss=["a","b"];for s in ss{print(s);}
            print(isSome(opt(false)));
            match opt(true){None{print("bad");}Some(v){print(v);}}
            match toLegacy(false){Ok(v){print(v);}Err(e){print(e);}}
            match toLegacy(true){Ok(v){print(v);}Err(e){print(e);}}
        }''',"false\n2.0\ntrue\ntrue\nfalse\ntrue\nfalse\na\nb\nfalse\n1.5\n7\n4\n")

    def test_sorted_collection_validation(self):
        for expr,message in (
            ('sortedMap([1,1],["a","b"])',"strictly increasing"),
            ('sortedMap([2,1],["a","b"])',"strictly increasing"),
            ('sortedMap([1,2],["a"])',"length mismatch"),
            ('sortedSet([true,false])',"strictly increasing"),
            ('sortedSet([0.0,-0.0])',"strictly increasing"),
        ):
            src=f'fn main(){{let result={expr};}}'
            with self.subTest(expr=expr),self.assertRaisesRegex(VantaError,message):
                self.execute(src)

    def test_nominal_checks(self):
        for src in (
            'fn main(){let value= None();}',
            'fn main(){let v:Option[Int]=Some("x");}',
            'fn main(){match Some(1){Some(v){print(v);}}}',
            'fn main(){match Some(1){Some(v){print(v);}None(v){}}}',
            'fn main(){let m=sortedMap([1],[2]);print(sortedMapFind(m,"x"));}',
            'fn main(){let m=sortedMap([1],[2]);print(m);}',
            'fn main(){let m:SortedMap[String,Int]=sortedMap([1],[2]);}',
            'fn main(){let s=sortedSet([1]);print(sortedMapContains(s,1));}',
            'fn main(){let v=Some(1);print(v==Some(1));}',
            'fn main(){let v=Some(1)?;}',
            'fn f()->Option[Int]{return Some(1);}fn g()->Result[Int,Int]{let x=f()?;return Ok(x);}fn main(){}',
        ):
            with self.subTest(src=src),self.assertRaises(VantaError):
                check(src)

    def test_balanced_large_set(self):
        # More than the legacy 256-element bound; lowest/highest/missing keys.
        keys=",".join(map(str,range(0,600,2)))
        src=f'fn main(){{let s=sortedSet([{keys}]);print(sortedSetContains(s,0));print(sortedSetContains(s,598));print(sortedSetContains(s,599));}}'
        self.assertEqual(self.execute(src,steps=1_000_000),"true\ntrue\nfalse\n")

if __name__=="__main__":unittest.main()
