"""Bounded local LLVM native list arena and fail-closed scalar ABI."""
import platform
import tempfile
import unittest
from pathlib import Path
from vanta.llvm_scalar import build_shared, emit_ir, Kernel, llvm_library
from vanta.bytecode import CompileError

class LLVMCollectionTests(unittest.TestCase):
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

    def test_nested_lists_and_loops(self):
        k=self.kernel("""
        fn hot(n:Int)->Int {
            let rows=[[n,1],[],[n+2,5]];
            var total=0;
            for row in rows {
               for x in row { total=total+x; }
            }
            return total+len(rows)+len(rows[1]);
        }""")
        for n in (0,-5,17):
            self.assertEqual(k.invoke(n),2*n+11)

    def test_scalar_leaf_types(self):
        k=self.kernel("""
        fn hot(n:Int)->Float {
            let values=[[-0.0,1.25],[]];
            return values[0][n];
        }""")
        self.assertEqual(k.invoke(1),1.25)
        import math
        self.assertEqual(math.copysign(1,k.invoke(0)),-1)
        k=self.kernel("""
        fn hot(n:Int)->Bool {
            let values=[true,false];
            return values[n];
        }""")
        self.assertIs(k.invoke(0),True)
        self.assertIs(k.invoke(1),False)

    def test_bounds_and_fatal_trap(self):
        k=self.kernel("""
        fn hot(n:Int)->Int {
            try {let a=[1,2];return a[n];}
            catch(code:Int){return 99;}
            finally {}
        }""")
        for i in (-1,2,2**63-1,-(2**63)):
            with self.assertRaisesRegex(RuntimeError,"index out of bounds"): k.invoke(i)
        self.assertEqual(k.invoke(1),2)

    def test_arena_shared_call_graph_with_hard_limit(self):
        k=self.kernel("""
        fn build(n:Int)->Int {let values=[n,n,n];return values[0];}
        fn hot(n:Int)->Int {
            var i=0;
            while i<n {i=build(i)+1;}
            return i;
        }""")
        self.assertEqual(k.invoke(100),100)
        with self.assertRaisesRegex(RuntimeError,"native list allocation budget"):
            k.invoke(300_000,steps=100_000_000)
        with self.assertRaisesRegex(RuntimeError,"step budget"):
            k.invoke(300_000,steps=20)
        # Each invocation starts with a fresh arena, including after a trap.
        self.assertEqual(k.invoke(1),1)

    def test_internal_list_signatures_and_fuel(self):
        from vanta.bytecode import compile_source
        from vanta.embed import Program, Limits, EmbedError
        source="""
        fn make(n:Int)->List[List[Int]] {return [[n,1],[],[n+1]];}
        fn sum(xs:List[List[Int]])->Int {
            var total=0;
            for row in xs {for x in row {total=total+x;}}
            return total;
        }
        fn hot(n:Int)->Int {return sum(make(n))+sum([]);}
        """
        k=self.kernel(source)
        with Program(compile_source(source+"fn main(){}").encode()) as vm:
            for n in (-7,0,3,1000):
                self.assertEqual(k.invoke(n),vm.invoke("hot",n).value)
            for steps in range(1,180):
                try: expected=vm.invoke("hot",3,limits=Limits(steps=steps)).value
                except EmbedError:
                    with self.assertRaisesRegex(RuntimeError,"step budget"):
                        k.invoke(3,steps=steps)
                else:
                    self.assertEqual(k.invoke(3,steps=steps),expected)

    def test_static_closure_and_nested_generic_specialization(self):
        source="""
        fn first[T](rows:List[List[T]])->T {return rows[0][0];}
        fn hot(n:Int)->Int {
            var base=n;
            let add=fn(x:Int)->Int capture(base:Int){return base+x;};
            base=100;
            return add(first[Int]([[2],[]]));
        }"""
        k=self.kernel(source)
        self.assertEqual(k.invoke(5),7)
        self.assertEqual(k.invoke(-1),1)

    def test_listflat_and_exact_fuel(self):
        from vanta.bytecode import compile_source
        from vanta.embed import Program, Limits, EmbedError
        # Over the chunk threshold; uneven last chunk and nested element
        # conformance both exercise the cached cost of the merged list.
        body=','.join('[n,'+str(i)+']' for i in range(131))
        source='fn rows(n:Int)->List[List[Int]]{return ['+body+'];}' \
               'fn hot(n:Int)->Int{let a=rows(n);return len(a)+a[130][1]+a[128][0];}'
        self.assertIn('LISTFLAT',compile_source(source+' fn main(){}'))
        k=self.kernel(source)
        with Program(compile_source(source+' fn main(){}').encode()) as vm:
            for n in (-7,0,17):
                self.assertEqual(k.invoke(n),vm.invoke('hot',n).value)
            lo,hi=1,3000
            while lo < hi:
                mid=(lo+hi)//2
                try:vm.invoke('hot',-7,limits=Limits(steps=mid))
                except EmbedError:lo=mid+1
                else:hi=mid
            for steps in range(lo-3,lo+4):
                try:expected=vm.invoke('hot',-7,limits=Limits(steps=steps)).value
                except EmbedError:
                    with self.assertRaisesRegex(RuntimeError,'step budget'):k.invoke(-7,steps=steps)
                else:self.assertEqual(k.invoke(-7,steps=steps),expected)

    def test_unsupported_boundary_and_operations(self):
        for source in (
            'fn hot(xs:List[Int])->Int{return len(xs);}',
            'fn hot(n:Int)->List[Int]{return [n];}',
            'fn hot(n:Int)->Bool{return [n]==[n];}',
            'fn hot(n:Int)->Int{return len(["unsupported"]);}',
        ):
            with self.subTest(source=source), self.assertRaises(CompileError):
                emit_ir(source+" fn main(){}", "hot")

if __name__=="__main__": unittest.main()
