"""Invocation-local immutable records and compiler-lowered closure graphs."""
import math
import platform
import tempfile
import unittest
from pathlib import Path
from vanta.llvm_scalar import build_shared, emit_ir, Kernel, llvm_library
from vanta.bytecode import CompileError, compile_source
from vanta.embed import Program, Limits, EmbedError

CLOSURES="""
fn choose(flag:Bool,n:Int)->Fn[Int] {
    if flag {let a:Fn[Int]=fn()->Int capture(n:Int){return n;};return a;}
    else {let b:Fn[Int]=fn()->Int capture(n:Int){return n*2;};return b;}
}
fn higher(f:Fn[Int])->Fn[Int] {
    let g:Fn[Int]=fn()->Int capture(f:Fn[Int]) {
        let local:Fn[Int]=fn()->Int capture(f:Fn[Int]){return f()+1;};
        return local();
    };return g;
}
fn hot(n:Int)->Int {
    var total=0;var x=n;
    let a=choose(true,x);x=99;
    let b=choose(false,n);
    let nested:List[List[Fn[Int]]]=[[a,b],[],[higher(b)]];
    for row in nested {for f in row {total=total+f();}}
    return total;
}
"""

class LLVMRecordTests(unittest.TestCase):
    def setUp(self):
        if platform.system()!="Linux" or platform.machine() not in ("x86_64","AMD64"):
            self.skipTest("LLVM pilot supported only on Linux x86-64")
        try: llvm_library()
        except CompileError:self.skipTest("optional LLVM shared library missing")
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.count=0

    def kernel(self, source, arity=1):
        path=Path(self.tmp.name)/f"record{self.count}.so";self.count+=1
        build_shared(source+"\nfn main(){}","hot",path)
        return Kernel(path,arity)

    def test_records_and_nominal_generic_enum(self):
        source="""
        record R{n:Int,ok:Bool}
        constraint Row=[R];
        record Box[T:Row]{value:T}
        enum Maybe[T:Row]{Value(T),Empty}
        fn make(n:Int)->Box[R]{return Box[R](R(n,true));}
        fn hot(n:Int)->Int {
            let box=make(n);
            let value=Maybe[R].Value(box.value);
            match value {
                Maybe[R].Value(r){if r.ok{return r.n;}return -1;}
                Maybe[R].Empty{return 0;}
            }
        }"""
        k=self.kernel(source)
        for n in (-17,0,19):self.assertEqual(k.invoke(n),n)

    def test_heterogeneous_record_float_signed_zero(self):
        k=self.kernel("""
            record Pair{b:Bool,f:Float}
            fn hot(n:Int)->Float {
               let r=Pair(n==0,-0.0);
               if r.b{return r.f;}return 0.5;
            }""")
        self.assertEqual(math.copysign(1,k.invoke(0)),-1)
        self.assertEqual(k.invoke(1),0.5)

    def test_first_class_closure_and_exact_fuel(self):
        k=self.kernel(CLOSURES)
        with Program(compile_source(CLOSURES+"\nfn main(){}").encode()) as vm:
            for n in (-4,0,7):self.assertEqual(k.invoke(n),vm.invoke("hot",n).value)
            lo,hi=1,3000
            while lo<hi:
                mid=(lo+hi)//2
                try:vm.invoke("hot",4,limits=Limits(steps=mid))
                except EmbedError:lo=mid+1
                else:hi=mid
            for steps in range(lo-8,lo+9):
                try:expected=vm.invoke("hot",4,limits=Limits(steps=steps)).value
                except EmbedError:
                    with self.assertRaisesRegex(RuntimeError,"step budget"):k.invoke(4,steps=steps)
                else:self.assertEqual(k.invoke(4,steps=steps),expected)

    def test_closure_capture_depth_bound(self):
        k=self.kernel("""
            fn seed()->Fn[Int]{
                let a:Fn[Int]=fn()->Int capture(){return 7;};return a;
            }
            fn wrap(f:Fn[Int])->Fn[Int]{
                let g:Fn[Int]=fn()->Int capture(f:Fn[Int]){return f();};
                return g;
            }
            fn hot(n:Int)->Int {
                var f=seed();var i=0;
                while i<n {f=wrap(f);i=i+1;}
                return f();
            }""")
        self.assertEqual(k.invoke(15),7)
        with self.assertRaisesRegex(RuntimeError,"record bounds exceeded"):k.invoke(16)
        self.assertEqual(k.invoke(0),7)

    def test_arena_exhaustion_and_recovery(self):
        k=self.kernel("""
            record R{n:Int,b:Bool}
            fn hot(n:Int)->Int {
                var i=0;
                while i<n {let r=R(i,true);i=r.n+1;}
                return i;
            }""")
        with self.assertRaisesRegex(RuntimeError,"allocation budget"):
            k.invoke(120_000,steps=100_000_000)
        self.assertEqual(k.invoke(2),2)

    def test_sorted_map_domain_errors_are_fatal(self):
        k=self.kernel("""
            fn hot(n:Int)->Int {
                try {
                    let m=sortedMap([1,n],[7,9]);
                    match sortedMapFind(m,n){
                        Some(v){return v;}None{return -1;}
                    }
                } catch(code:Int){return 123;} finally {}
            }""")
        self.assertEqual(k.invoke(2),9)
        with self.assertRaisesRegex(RuntimeError,"strictly increasing"):
            k.invoke(1)

    def test_external_opaque_values_rejected(self):
        for src in (
            'record R{x:Int} fn hot(n:Int)->R{return R(n);}',
            'record R{x:Int} fn hot(r:R)->Int{return r.x;}',
            'record R{x:Int} fn hot(n:Int)->List[R]{return [R(n)];}',
            'fn hot(n:Int)->Fn[Int]{let f:Fn[Int]=fn()->Int capture(n:Int){return n;};return f;}',
            'record R{x:String} fn hot(n:Int)->String{let r=R("x");return r.x;}',
        ):
            with self.subTest(src=src),self.assertRaises(CompileError):
                emit_ir(src+" fn main(){}","hot")

if __name__=="__main__":unittest.main()
