import ctypes as C
import math
import platform
import random
import struct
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
            'fn hot(a:Int)->Int{let x=untrusted("unsupported");return a;} fn main(){}',
            "fn hot(a:Int)->Int{print(a);return a;} fn main(){}",
            "fn hot(a:String)->Int{return 1;} fn main(){}",
            'fn callee(a:Int)->Int {let x=untrusted("unsupported");return a;} fn hot(a:Int)->Int{return callee(a);} fn main(){}',
        ):
            with self.subTest(source=source),self.assertRaises(CompileError):emit_ir(source,"hot")

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.dir=Path(self.tmp.name);self.counter=0

    def native(self, source, argc=1):
        if platform.system()!="Linux" or platform.machine() not in ("x86_64","AMD64"):
            self.skipTest("LLVM pilot supported only on Linux x86-64")
        try:llvm_library()
        except CompileError:self.skipTest("optional LLVM shared library missing")
        p=self.dir/("kernel.so" if not self.counter else f"kernel-{self.counter}.so")
        self.counter+=1
        build_shared(source,"hot",p,optimized_ir=self.dir/"kernel.ll")
        return Kernel(p,argc)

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

    def assertSame(self, actual, expected):
        self.assertIs(type(actual),type(expected))
        if type(actual) is float:
            self.assertEqual(struct.pack("!d",actual),struct.pack("!d",expected))
        else:self.assertEqual(actual,expected)

    def fuel_boundaries(self, source, args, maximum):
        kernel=self.native(source,len(args))
        with Program(compile_source(source).encode()) as vm:
            for steps in range(1,maximum):
                try:expected=vm.invoke("hot",*args,limits=Limits(steps=steps)).value
                except EmbedError:
                    with self.assertRaisesRegex(RuntimeError,"step budget"):kernel.invoke(*args,steps=steps)
                else:self.assertSame(kernel.invoke(*args,steps=steps),expected)

    def test_nested_calls_and_recursion(self):
        src="""fn inc(x:Int)->Int {return x+1;}
        fn down(n:Int)->Int {
            if n<=0 {return 0;} return inc(down(n-1));
        }
        fn hot(n:Int)->Int {return down(n);}
        fn main() {}"""
        k=self.native(src)
        with Program(compile_source(src).encode()) as vm:
            for n in (-1,0,1,10,126):
                self.assertSame(k.invoke(n),vm.invoke("hot",n).value)
            with self.assertRaisesRegex(RuntimeError,"call depth"):k.invoke(128)
            with self.assertRaises(EmbedError):vm.invoke("hot",128)
        self.fuel_boundaries(src,(4,),200)

    def test_shared_operand_stack_limit(self):
        # Each suspended caller keeps 48 live operands while recursively
        # evaluating the right-hand side; the total can exceed 4096 before
        # hitting the separate 128-frame limit.
        expr="1+("*48+"hot(n-1)"+")"*48
        src="fn hot(n:Int)->Int {if n<=0 {return 0;} return "+expr+";} fn main(){}"
        k=self.native(src)
        with Program(compile_source(src).encode()) as vm:
            self.assertSame(k.invoke(50),vm.invoke("hot",50).value)
            with self.assertRaisesRegex(RuntimeError,"operand stack limit"):k.invoke(100)
            with self.assertRaises(EmbedError):vm.invoke("hot",100)

    def test_call_overflow_and_unit_bool_signatures(self):
        src="""fn plus(a:Int)->Int {return a+1;}
        fn hot(a:Int)->Int {return plus(a);}
        fn main(){}"""
        k=self.native(src)
        with self.assertRaisesRegex(RuntimeError,"overflow"):k.invoke(2**63-1)
        with self.assertRaisesRegex(RuntimeError,"step budget"):k.invoke(2**63-1,steps=2)
        with Program(compile_source(src).encode()) as vm:
            with self.assertRaises(EmbedError):vm.invoke("hot",2**63-1)
        src="""fn silent()->Unit {} fn hot(a:Bool)->Bool {silent();return !a;} fn main(){}"""
        k=self.native(src)
        self.assertEqual(k.parameter_types,("Bool",));self.assertEqual(k.result_type,"Bool")
        self.assertIs(k.invoke(True),False)
        self.assertIs(k.invoke(False),True)
        with self.assertRaises(ValueError):k.invoke(0)
        # Even an untyped caller of the raw ABI cannot pass a noncanonical Bool.
        out=C.c_int64()
        self.assertEqual(k._call(1000,C.byref(out),2),3)
        self.fuel_boundaries(src,(True,),30)

    def test_unit_and_zero_arity_metadata(self):
        k=self.native("fn hot()->Unit {} fn main(){}",0)
        self.assertEqual(k.parameter_types,());self.assertEqual(k.result_type,"Unit")
        self.assertIsNone(k.invoke())
        with self.assertRaises(ValueError):k.invoke(None)
        src="fn hot(a:Float)->Float{return a-a;} fn main(){}"
        k=self.native(src)
        self.assertSame(k.invoke(1.0),0.0)
        # Default IEEE arithmetic treats the two zero signs as equal while
        # preserving signed zero for operations where it affects the result.
        src="fn hot(a:Float)->Bool{return a == -0.0;} fn main(){}"
        k=self.native(src)
        self.assertIs(k.invoke(0.0),True);self.assertIs(k.invoke(-0.0),True)

    def test_modulo_signed_and_zero(self):
        src="fn hot(a:Int,b:Int)->Int{return a%b;} fn main(){}"
        k=self.native(src,2)
        with Program(compile_source(src).encode()) as vm:
            for a,b in [(7,3),(-7,3),(7,-3),(-7,-3),(-(2**63),-1),(-(2**63),3),
                        (2**63-1,-(2**63)),(1,-(2**63)),(0,-1)]:
                self.assertSame(k.invoke(a,b),vm.invoke("hot",a,b).value)
                self.assertEqual(k.invoke(a,b),a%b)
            with self.assertRaisesRegex(RuntimeError,"division by zero"):k.invoke(1,0)
            with self.assertRaises(EmbedError):vm.invoke("hot",1,0)
        self.fuel_boundaries(src,(-3,2),20)

    def test_integer_division_rounds_once(self):
        src="fn hot(a:Int,b:Int)->Float{return a/b;} fn main(){}"
        k=self.native(src,2);rng=random.Random(8127)
        extremes=[-(2**63),-(2**53)-1,-3,-1,0,1,3,2**53+1,2**63-1]
        cases=[(a,b) for a in extremes for b in extremes if b]
        cases.extend((rng.randint(-(2**63),2**63-1),rng.randint(-(2**63),2**63-1) or 1)
                     for _ in range(1000))
        with Program(compile_source(src).encode()) as vm:
            for a,b in cases:
                self.assertSame(k.invoke(a,b),vm.invoke("hot",a,b).value)
                self.assertSame(k.invoke(a,b),a/b)
            with self.assertRaisesRegex(RuntimeError,"division by zero"):k.invoke(1,0)
        self.fuel_boundaries(src,(2**63-1,-3),20)

    def test_float_operations_and_finite_checks(self):
        src="""fn f(a:Float,b:Int)->Float {return -(a+b)*1.25/2.0;}
        fn hot(a:Float,b:Int)->Float {return f(a,b);}
        fn main() {}"""
        k=self.native(src,2)
        self.assertEqual(k.parameter_types,("Float","Int"));self.assertEqual(k.result_type,"Float")
        with Program(compile_source(src).encode()) as vm:
            for a,b in [(0.,0),(-0.,0),(1.5,3),(-3.75,12),(5e-324,0),(-5e-324,0),
                        (1e100,-200),(0.,2**53+1),(-1.5,-3)]:
                self.assertSame(k.invoke(a,b),vm.invoke("hot",a,b).value)
            with self.assertRaisesRegex(RuntimeError,"non-finite"):k.invoke(1.7e308,0)
            with self.assertRaises(EmbedError):vm.invoke("hot",1.7e308,0)
        for bad in (1,True,float("inf"),float("nan")):
            with self.assertRaises(ValueError):k.invoke(bad,0)
        out=C.c_int64()
        self.assertEqual(k._call(1000,C.byref(out),0x7ff0000000000000,0),3)
        self.fuel_boundaries(src,(-5.0,8),60)
        k=self.native("fn hot(a:Float)->Float{return 1.0/a;} fn main(){}")
        for divisor in (0.,-0.):
            with self.assertRaisesRegex(RuntimeError,"division by zero"):k.invoke(divisor)

    def test_mixed_comparison_exactness(self):
        src="""fn hot(a:Int,b:Float)->Int {
            var result=0;
            if a<b {result=result+1;} if a<=b {result=result+2;}
            if a==b {result=result+4;} if a!=b {result=result+8;}
            if a>b {result=result+16;} if a>=b {result=result+32;}
            if b>a {result=result+64;} if b==a {result=result+128;}
            if b<=a {result=result+256;} return result;
        } fn main() {}"""
        k=self.native(src,2);rng=random.Random(517)
        ints=[-(2**63),-(2**53)-1,-1,0,1,2**53+1,2**63-1]
        floats=[-1e200,-float(2**63),-float(2**53),-.25,-5e-324,-0.,0.,5e-324,.25,float(2**53),float(2**63),1e200]
        cases=[(a,b) for a in ints for b in floats]
        for _ in range(200):
            a=rng.randint(-(2**63),2**63-1);cases.append((a,math.nextafter(float(a),rng.choice([-math.inf,math.inf]))))
        with Program(compile_source(src).encode()) as vm:
            for a,b in cases:
                self.assertSame(k.invoke(a,b),vm.invoke("hot",a,b).value)
                self.assertEqual(k.invoke(a,b),sum(1<<i for i,v in enumerate(
                    (a<b,a<=b,a==b,a!=b,a>b,a>=b,b>a,b==a,b<=a)) if v))
        self.fuel_boundaries(src,(2**53+1,float(2**53)),100)

    def test_lexical_slot_reuse_and_float_join(self):
        src="""fn hot(n:Int)->Float {
            var s=0.0;
            var i=0;
            while i<n {
                if i%2==0 {let a=2; s=s+a;}
                else {let b=0.5; s=s+b;}
                i=i+1;
            }
            let result=3.5;
            return s/result;
        } fn main() {}"""
        k=self.native(src)
        with Program(compile_source(src).encode()) as vm:
            for n in (0,1,2,5,100):self.assertSame(k.invoke(n),vm.invoke("hot",n).value)

if __name__=="__main__":unittest.main()
