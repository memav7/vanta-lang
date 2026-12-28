"""Trusted LLVM UTF-8 string values within an invocation."""
import platform
import tempfile
import unittest
from pathlib import Path
from vanta.llvm_scalar import build_shared, emit_ir, Kernel, llvm_library
from vanta.bytecode import CompileError, compile_source
from vanta.embed import Program, Limits, EmbedError

class LLVMStringTests(unittest.TestCase):
    def setUp(self):
        if platform.system()!="Linux" or platform.machine() not in ("x86_64","AMD64"):
            self.skipTest("LLVM pilot supported only on Linux x86-64")
        try:llvm_library()
        except CompileError:self.skipTest("optional LLVM shared library missing")
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.count=0

    def kernel(self,source):
        path=Path(self.tmp.name)/f"string{self.count}.so";self.count+=1
        build_shared(source+"\nfn main(){}","hot",path)
        return Kernel(path,1)

    def test_utf8_concat_codepoints_and_embedded_nul(self):
        source=r'''
        fn hot(n:Int)->Int {
            let t=["","हिन्दी🌟","a\u0000b","e\u0301"];
            let s=t[n]+t[n];
            return len(s);
        }'''
        k=self.kernel(source)
        with Program(compile_source(source+" fn main(){}").encode()) as vm:
            for n in range(4):self.assertEqual(k.invoke(n),vm.invoke("hot",n).value)

    def test_utf8_unsigned_order_and_deep_equality(self):
        source=r'''
        fn hot(n:Int)->Bool{
            let t=["\u0000","a","é","ह","🌍"];
            if n<4 {return t[n]<t[n+1];}
            return [["x","🌍"],[]]==[["x","🌍"],[]];
        }'''
        k=self.kernel(source)
        for n in range(5):self.assertTrue(k.invoke(n))
        k=self.kernel(r'fn hot(n:Int)->Bool {let t=["a","a\u0000","b"];return t[n]==("a"+"b");}')
        self.assertFalse(k.invoke(0));self.assertFalse(k.invoke(1))

    def test_long_string_and_list_equality_exact_step_fuel(self):
        source='''record R{t:String}
        fn make(n:Int)->String {
            var s="é";var i=0;while i<n {s=s+s;i=i+1;} return s;
        }
        fn hot(n:Int)->Int {
            let r=R(make(n));
            let xs=[[r.t,"a"],[]];let ys=[[make(n),"a"],[]];
            if r.t<"🌍" && xs==ys {return len(r.t);}return -1;
        }'''
        k=self.kernel(source)
        with Program(compile_source(source+" fn main(){}").encode()) as vm:
            for n in (0,4,7,8):self.assertEqual(k.invoke(n),vm.invoke("hot",n).value)
            lo,hi=1,3000
            while lo<hi:
                mid=(lo+hi)//2
                try:vm.invoke("hot",8,limits=Limits(steps=mid))
                except EmbedError:lo=mid+1
                else:hi=mid
            for steps in range(lo-16,lo+17):
                try:expected=vm.invoke("hot",8,limits=Limits(steps=steps)).value
                except EmbedError:
                    with self.assertRaisesRegex(RuntimeError,"step budget"):k.invoke(8,steps=steps)
                else:self.assertEqual(k.invoke(8,steps=steps),expected)

    def test_captured_string_and_string_sorted_map(self):
        k=self.kernel("""
        fn hot(n:Int)->Int{
            let text="é"+"✦";
            let f:Fn[Int,Int]=fn(x:Int)->Int capture(text:String){return len(text)+x;};
            let m=sortedMap(["é","ह","🌍"],[5,7,9]);
            match sortedMapFind(m,"ह"){
                Some(v){return f(v+n);}None{return 0;}
            }
        }""")
        self.assertEqual(k.invoke(1),10)

    def test_string_length_and_arena_caps(self):
        k=self.kernel('fn hot(n:Int)->Int {var s="x";var i=0;while i<n{s=s+s;i=i+1;}return len(s);}')
        self.assertEqual(k.invoke(19),524288)
        with self.assertRaisesRegex(RuntimeError,"string byte limit"):k.invoke(20)
        k=self.kernel('fn hot(n:Int)->Int {var i=0;while i<n {let x="abcdefghij";i=i+len(x);}return i;}')
        with self.assertRaisesRegex(RuntimeError,"allocation budget"):k.invoke(3_000_000,steps=100_000_000)
        self.assertEqual(k.invoke(10),10)

    def test_untrusted_and_external_text_rejected(self):
        for src in ('fn hot(x:String)->Int{return len(x);}',
                    'fn hot(n:Int)->String{return "x";}',
                    'fn hot(n:Int)->List[String]{return ["x"];}' ,
                    'fn hot(n:Int)->Int{let x=untrusted("x");return n;}'):
            with self.subTest(src=src),self.assertRaises(CompileError):emit_ir(src+" fn main(){}","hot")

if __name__=="__main__":unittest.main()
