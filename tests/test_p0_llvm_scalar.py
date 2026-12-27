import platform
import tempfile
import unittest
from pathlib import Path
from vanta.llvm_scalar import emit_ir, build_shared, Kernel, llvm_library
from vanta.bytecode import CompileError, compile_source
from vanta.embed import Program, Limits, EmbedError

SRC="""fn hot(n:Int)->Int {
    var s=0;var i=0;
    while i<n {
        if i!=3 && i<3 {s=s+i;} else {s=s+i*2;}
        i=i+1;
    }
    return s;
}
fn main() {}"""

class LLVMScalarTests(unittest.TestCase):
    def test_ir_and_rejection(self):
        self.assertEqual(emit_ir(SRC,"hot"),emit_ir(SRC,"hot"))
        self.assertIn("llvm.sadd.with.overflow",emit_ir(SRC,"hot"))
        for source in (
            "fn hot(a:Int)->Int{return len([a]);} fn main(){}",
            "fn hot(a:Int)->Int{print(a);return a;} fn main(){}",
            "fn hot(a:Float)->Int{return 1;} fn main(){}",
            "fn hot(a:Int)->Int{let x=a%2;return x;} fn main(){}",
        ):
            with self.subTest(source=source),self.assertRaises(CompileError):emit_ir(source,"hot")

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.dir=Path(self.tmp.name)

    def native(self, source):
        if platform.system()!="Linux" or platform.machine() not in ("x86_64","AMD64"):
            self.skipTest("LLVM pilot supported only on Linux x86-64")
        try:llvm_library()
        except CompileError:self.skipTest("optional LLVM shared library missing")
        p=self.dir/"kernel.so"
        build_shared(source,"hot",p,optimized_ir=self.dir/"kernel.ll")
        return Kernel(p,1)

    def test_machine_code_and_vm_equivalence(self):
        k=self.native(SRC)
        ir=(self.dir/"kernel.ll").read_text()
        self.assertIn("phi i64",ir)
        self.assertNotIn("alloca i64",ir)
        with Program(compile_source(SRC).encode()) as vm:
            for n in (-5,0,1,2,4,100,1000):
                self.assertEqual(k.invoke(n),vm.invoke("hot",n).value)
            # Every budget boundary is checked against native VM semantics.
            for steps in range(1,160):
                try:
                    expected=vm.invoke("hot",4,limits=Limits(steps=steps)).value
                except EmbedError:
                    with self.assertRaisesRegex(RuntimeError,"step budget"):k.invoke(4,steps=steps)
                else:
                    self.assertEqual(k.invoke(4,steps=steps),expected)

    def test_overflow_and_input_bounds(self):
        src="fn hot(a:Int)->Int{return a+1;} fn main(){}"
        k=self.native(src)
        self.assertEqual(k.invoke(5),6)
        with self.assertRaisesRegex(RuntimeError,"overflow"):k.invoke(2**63-1)
        with self.assertRaisesRegex(RuntimeError,"step budget"):k.invoke(2**63-1,steps=2)
        for value in (True,2**63,-2**63-1):
            with self.assertRaises(ValueError):k.invoke(value)
        with self.assertRaises(ValueError):Kernel(self.dir/"kernel.so",0)

if __name__=="__main__":unittest.main()
