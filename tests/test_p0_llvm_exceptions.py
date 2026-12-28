"""Direct LLVM exception lowering: explicit guest throws only."""
import ctypes as C
import platform
import tempfile
import unittest
from pathlib import Path
from vanta.llvm_scalar import build_shared, Kernel, llvm_library
from vanta.bytecode import CompileError

class LLVMExceptionTests(unittest.TestCase):
    def setUp(self):
        if platform.system()!="Linux" or platform.machine() not in ("x86_64","AMD64"):
            self.skipTest("LLVM pilot supported only on Linux x86-64")
        try: llvm_library()
        except CompileError: self.skipTest("optional LLVM shared library missing")
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.count=0

    def kernel(self, function, arity=1):
        path=Path(self.tmp.name)/f"kernel{self.count}.so"
        self.count+=1
        build_shared(function+"\nfn main(){}","hot",path)
        return Kernel(path,arity)

    def test_throw_unwinds_calls_and_discards_operands(self):
        k=self.kernel("""
        fn leaf(code:Int)->Int {throw code;}
        fn rec(n:Int)->Int {if n<=0 {return leaf(17);} return 99+rec(n-1);}
        fn hot(n:Int)->Int {try {return 10+rec(n);} catch(code:Int){return code+1;}}
        """)
        self.assertEqual(k.invoke(0),18)
        self.assertEqual(k.invoke(70),18)
        with self.assertRaisesRegex(RuntimeError,"call depth"): k.invoke(130)

    def test_nested_catch_finally_and_mutated_locals(self):
        k=self.kernel("""
        fn hot(n:Int)->Int {
          var result=1;
          try {
            try {result=n;throw 8;}
            catch(code:Int){result=result+code;throw code+1;}
            finally {result=result*2;}
          } catch(code:Int){return result+code;}
          return 0;
        }""")
        for n in (0,1,13,-4):
            self.assertEqual(k.invoke(n),(n+8)*2+9)

    def test_finally_return_and_normal_path(self):
        k=self.kernel("""
        fn bad(n:Int)->Int {throw n;}
        fn hot(n:Int)->Int {
            try {return bad(n);} finally {return 19;}
        }""")
        self.assertEqual(k.invoke(42),19)
        k=self.kernel("""
        fn hot(n:Int)->Int {
            var x=4;
            try {if n>0 {return x;} x=6;} finally {x=x+1;}
            return x;
        }""")
        self.assertEqual(k.invoke(1),4)
        self.assertEqual(k.invoke(0),7)

    def test_fatal_traps_are_not_catchable(self):
        k=self.kernel("""
        fn hot(n:Int)->Int {
            try {return n+1;}
            catch(code:Int){return 23;}
            finally {return 7;}
        }""")
        self.assertEqual(k.invoke(0),7)
        with self.assertRaisesRegex(RuntimeError,"overflow"): k.invoke(2**63-1)
        with self.assertRaisesRegex(RuntimeError,"step budget"): k.invoke(0,steps=3)
        k=self.kernel("""
        fn hot(n:Int)->Int {
            try {while true {}}
            catch(code:Int){return 23;}
            finally {return 7;}
        }""")
        with self.assertRaisesRegex(RuntimeError,"step budget"): k.invoke(0,steps=100)

    def test_exception_fuel_boundaries(self):
        from vanta.bytecode import compile_source
        from vanta.embed import Program, Limits, EmbedError
        source="""
        fn bad(n:Int)->Int{throw n;}
        fn hot(n:Int)->Int{
            var result=0;
            try {
                try{result=1+bad(n);}
                catch(code:Int){result=code;throw code+1;}
                finally{result=result*2;}
            } catch(code:Int){return result+code;}
            return 0;
        }"""
        k=self.kernel(source)
        with Program(compile_source(source+"fn main(){}").encode()) as vm:
            for steps in range(1,100):
                try: expected=vm.invoke("hot",3,limits=Limits(steps=steps)).value
                except EmbedError:
                    with self.assertRaisesRegex(RuntimeError,"step budget"):
                        k.invoke(3,steps=steps)
                else: self.assertEqual(k.invoke(3,steps=steps),expected)

    def test_uncaught_exception_redacted_at_wrapper_boundary(self):
        k=self.kernel("fn hot(n:Int)->Int{throw n;}")
        with self.assertRaisesRegex(RuntimeError,"^uncaught guest exception$"):
            k.invoke(987)
        out=C.c_int64()
        self.assertEqual(k._call(1000,C.byref(out),987),8)
        self.assertEqual(out.value,987)

if __name__=="__main__": unittest.main()
