"""Bounded LLVM native list arena and pointer-free collection ABI."""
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

    def test_external_collection_roundtrip(self):
        import math
        k=self.kernel("""
        fn pick(rows:List[List[Float]],i:Int)->List[Float]{return rows[i];}
        fn hot(rows:List[List[Float]],i:Int)->List[List[Float]] {
            return [pick(rows,i),[],pick(rows,0)];
        }""",2)
        self.assertEqual(k.parameter_types,("List[List[Float]]","Int"))
        self.assertEqual(k.result_type,"List[List[Float]]")
        result=k.invoke(((1.25,),(-0.0,2.5)),1)
        self.assertEqual(result,[[-0.0,2.5],[],[1.25]])
        self.assertEqual(math.copysign(1,result[0][0]),-1)
        for args in (([["x"]],0),([[float("inf")]],0),([[True]],0),([[1]],0)):
            with self.subTest(args=args),self.assertRaises(ValueError):k.invoke(*args)
        with self.assertRaisesRegex(RuntimeError,"output cell limit"):
            k.invoke([[1.25],[-0.0,2.5]],1,max_output_cells=6)
        with self.assertRaisesRegex(RuntimeError,"index out of bounds"):k.invoke([],0)
        with self.assertRaisesRegex(RuntimeError,"step budget"):k.invoke([[1.25]],0,steps=2)
        # Arena and outputs are invocation-owned and never reused after an error.
        self.assertEqual(k.invoke([[1.25]],0),[[1.25],[],[1.25]])

    def test_external_raw_wire_rejects_invalid_inputs(self):
        import ctypes as C
        k=self.kernel("fn hot(x:List[Bool],n:Float)->List[Bool]{return x;}",2)
        def raw(cells,*,fuel=1000000,cap=8,claimed=None):
            data=(C.c_int64*len(cells))(*cells)
            output=(C.c_int64*8)()
            count=C.c_uint64(0)
            code=k._call(fuel,data,len(cells) if claimed is None else claimed,
                         output,cap,C.byref(count))
            return code,count.value,list(output)[:count.value]
        self.assertEqual(raw([2,0,1,0]),(0,3,[2,0,1]))
        for cells in ([2,0,2,0],[3,0,1,0],[1,-1,0],[-1],[100001],[],
                      [0,0,0],[0,0x7ff0000000000000],[0,0x7ff8000000000000]):
            with self.subTest(cells=cells):self.assertEqual(raw(cells)[:2],(3,0))
        self.assertEqual(raw([0,0],fuel=0)[:2],(3,0))
        self.assertEqual(raw([0,0],claimed=2_000_000)[:2],(3,0))
        self.assertEqual(raw([0,0],cap=2_000_000)[:2],(3,0))
        self.assertEqual(raw([2,0,1,0],cap=2)[:2],(12,0))
        self.assertEqual(raw([1,0,0]),(0,2,[1,0]))

    def test_external_zero_arg_and_large_input(self):
        k=self.kernel("fn hot()->List[Int]{return [1,2,3];}",0)
        self.assertEqual(k.invoke(),[1,2,3])
        k=self.kernel("fn hot(xs:List[Int])->Int{return len(xs)+xs[99999];}")
        self.assertEqual(k.invoke([7]*100000),100007)
        with self.assertRaises(ValueError):k.invoke([0]*100001)
        with self.assertRaisesRegex(RuntimeError,"step budget"):k.invoke([7]*100000,steps=1000)
        # Deep shapes are bounded by the frontend and native wire limits, and
        # no pointer-bearing host handles are accepted.
        k=self.kernel("fn hot(xs:List[List[Bool]])->Bool{return xs[0][0];}")
        with self.assertRaises(ValueError):k.invoke([[1]])
        self.assertIs(k.invoke([[True]]),True)

    def test_external_arena_and_expansion_limits(self):
        k=self.kernel("fn hot(xs:List[List[List[List[List[Int]]]]])->Int{return len(xs);}")
        # The pointer-free wire fits, but arena header overhead exhausts
        # eight MiB. Native decoder rejects before calling guest code.
        with self.assertRaisesRegex(RuntimeError,"native list allocation budget"):
            k.invoke([[[[[]]]]]*100000)
        self.assertEqual(k.invoke([]),0)
        k=self.kernel("fn hot(xs:List[Int])->List[List[Int]]{return [xs,xs,xs];}")
        self.assertEqual(k.invoke([4,5],max_output_cells=10),[[4,5],[4,5],[4,5]])
        with self.assertRaisesRegex(RuntimeError,"output cell limit"):
            k.invoke([4,5],max_output_cells=9)

    def test_deep_collection_equality_exact_fuel(self):
        from vanta.bytecode import compile_source
        from vanta.embed import Program, Limits, EmbedError
        source="""
        fn hot(n:Int)->Bool{
            if n==0{return [1,2]==[1];}
            if n==1{return [[1,2],[3]]!=[[9,2],[3]];}
            if n==2{return [[1,2],[3]]==[[1,2],[9]];}
            return [[1,2],[],[3]]==[[1,2],[],[3]];
        }"""
        k=self.kernel(source)
        with Program(compile_source(source+'fn main(){}').encode()) as vm:
            for n in range(4):
                for steps in range(1,140):
                    try:expected=vm.invoke('hot',n,limits=Limits(steps=steps)).value
                    except EmbedError:
                        with self.assertRaisesRegex(RuntimeError,'step budget'):k.invoke(n,steps=steps)
                    else:self.assertIs(k.invoke(n,steps=steps),expected)
        k=self.kernel("fn hot(a:List[List[Float]],b:List[List[Float]])->Bool{return a==b;}",2)
        self.assertTrue(k.invoke([[-0.0]],[ [0.0] ]))
        self.assertFalse(k.invoke([[-0.0]],[[0.25]]))
        self.assertTrue(k.invoke([],[]))

    def test_unsupported_boundary_and_operations(self):
        for source in (
            'fn hot(n:Int)->Int{let x=untrusted("unsupported");return n;}',
        ):
            with self.subTest(source=source), self.assertRaises(CompileError):
                emit_ir(source+" fn main(){}", "hot")

if __name__=="__main__": unittest.main()
