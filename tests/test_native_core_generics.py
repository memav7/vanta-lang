"""Cross-engine tests for dependent scalar generic signatures."""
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
EXAMPLE=ROOT/"examples/native_core_generics.vanta"


class GenericContainers(unittest.TestCase):
    def assert_cross_engine(self, src, expected):
        out=io.StringIO()
        run(src,output=out)
        self.assertEqual(out.getvalue(),expected)
        bytecode=compile_source(src)
        self.assertEqual(compile_source(src),bytecode)
        # The unchanged native instruction set must accept the concrete output.
        with tempfile.TemporaryDirectory() as tmp:
            directory=Path(tmp)
            artifact=directory/"generic.vbc"
            artifact.write_text(bytecode,encoding="utf-8")
            vm=subprocess.run([str(VM),"run",str(artifact)],capture_output=True,
                              text=True,timeout=15)
            self.assertEqual(vm.returncode,0,vm.stderr)
            self.assertEqual(vm.stdout,expected)
            aot=build_native(src,directory/"generic-aot")
            native=subprocess.run([str(aot)],capture_output=True,text=True,timeout=15)
            self.assertEqual(native.returncode,0,native.stderr)
            self.assertEqual(native.stdout,expected)

    @unittest.skipUnless(VM.exists() and (shutil.which("g++") or shutil.which("c++")),
                         "build native VVM and install C++ compiler for cross-engine tests")
    def test_example(self):
        self.assert_cross_engine(EXAMPLE.read_text(encoding="utf-8"),
                                 "42\n1\n2.5\napproved\ncopied\nready\ntrue\nfalse\n")

    @unittest.skipUnless(VM.exists() and (shutil.which("g++") or shutil.which("c++")),
                         "build native VVM and install C++ compiler for cross-engine tests")
    def test_result_and_option_propagation(self):
        # Exercise legacy Result[Int,Int] and record-backed Results, both
        # parameter positions, checked early returns and contextual empty lists.
        self.assert_cross_engine("""
        fn fail[T](value:T)->Result[Int,T] { return Err(value); }
        fn propagate[T](value:T)->Result[T,T] {
            let unused = fail[T](value)?;
            return Ok(value);
        }
        fn take[T](items:List[T])->Option[T] {
            if len(items)==0 { return None(); }
            return Some(items[0]);
        }
        fn present[T](items:List[T])->Option[Int] {
            let unused = take[T](items)?;
            return Some(1);
        }
        fn transform[T](items:List[T])->List[T] {
            let copied:List[T] = items; return copied;
        }
        fn main() {
            match propagate[Int](-2) { Ok(v){print(v);} Err(e){print(e);} }
            match propagate[Bool](false) { Ok(v){print(v);} Err(e){print(e);} }
            match propagate[Float](3.5) { Ok(v){print(v);} Err(e){print(e);} }
            match propagate[String]("wrong"){ Ok(v){print(v);} Err(e){print(e);} }
            match present[String]([]){ Some(v){print(v);} None{print("none");} }
            match present[Bool]([true]){ Some(v){print(v);} None{print("none");} }
            print(len(transform[Int]([])));
        }""","-2\nfalse\n3.5\nwrong\nnone\n1\n0\n")

    def test_invalid_generic_types_and_instantiations(self):
        cases=(
            'fn main(){let x:List[T]=[];}',
            'fn main(){let x:Option[T]=None();}',
            'fn wrong()->Result[T,String]{return Err("bad");} fn main(){}',
            'record R{x:Result[Int,T]} fn main(){}',
            'fn wrong[T](x:T)->Option[T]{return Some("bad");} fn main(){let x=wrong[String]("a");}',
            'fn wrong[T](x:T)->Option[List[T]]{return Some([x]);} fn main(){}',
            'fn wrong[T](x:List[List[List[List[List[List[List[List[List[List[List[List[List[List[List[List[List[T]]]]]]]]]]]]]]]]])->Int{return len(x);} fn main(){}',
            'fn wrong[T](x:List[Option[List[T]]])->Int{return len(x);} fn main(){}',
            'fn wrong[T](x:List[T])->Int{return len(x);} fn main(){print(wrong[Int]([true]));}',
            'fn wrong[T](x:List[T])->Int{return len(x);} fn main(){print(wrong[UntrustedString]([]));}',
            'fn wrong[T](x:List[T])->Int{return len(x);} fn main(){print(wrong([1]));}',
            'fn wrong[T](x:SortedMap[T,Int,Bool])->Int{return 0;} fn main(){}',
            'fn wrong[T](x:Map[T,Int])->Int{return 0;} fn main(){}',
            'fn wrong[T](x:Option[T])->Bool{match x{Some(v){return true;}}} fn main(){}',
            'fn wrong[T](x:T)->Result[T,Int]{let v=x?; return Ok(v);} fn main(){}',
        )
        for src in cases:
            with self.subTest(src=src),self.assertRaises(VantaError):
                check(src)
            with self.subTest(compiler=src),self.assertRaises(VantaError):
                compile_source(src)

    def test_template_specialization_is_static_and_bounded(self):
        funcs=check('fn count[T](xs:List[T])->Int{return len(xs);} fn main(){}')
        self.assertEqual(set(funcs),{"main",*("__v8_generic_count_"+t for t in ("Int","Bool","Float","String"))})
        for typ in ("Int","Bool","Float","String"):
            self.assertEqual(funcs["__v8_generic_count_"+typ].params,(("xs",f"List[{typ}]"),))
        # Unused template instantiations remain checked for every scalar type.
        with self.assertRaises(VantaError):
            check('fn bad[T](x:T)->Result[Int,T]{return Err(1);} fn main(){}')


if __name__=="__main__":
    unittest.main()
