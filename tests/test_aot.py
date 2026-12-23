import io, shutil, subprocess, tempfile, unittest
from pathlib import Path
from vanta.aot import emit_cpp, build_native, AOTError
from vanta.lang import run, VantaError
from vanta.__main__ import native_library
CXX=shutil.which("g++") or shutil.which("c++")

@unittest.skipUnless(CXX,"C++ compiler unavailable")
class NativeAOTTests(unittest.TestCase):
    def execute(self,source,args=()):
        with tempfile.TemporaryDirectory() as d:
            p=build_native(source,Path(d)/"prog",cxx=CXX)
            return subprocess.run([str(p),*map(str,args)],capture_output=True,text=True,timeout=10)
    def test_original_example(self):
        source=(Path(__file__).resolve().parents[1]/"examples/hello.vanta").read_text()
        expected=io.StringIO();run(source,natives=native_library(),output=expected)
        result=self.execute(source)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout,expected.getvalue())
    def test_runtime_args_fused_and_overflow(self):
        source="fn main() { let v=argInts(); print(sumSquares(v)); }"
        for args,expected in [([1,-2,3],"14\n"),([],"0\n"),([3037000499],"9223372030926249001\n")]:
            result=self.execute(source,args)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(result.stdout,expected)
        result=self.execute(source,[3037000500])
        self.assertNotEqual(result.returncode,0)
        self.assertIn("overflow",result.stderr)
    def test_fallback_checked_and_overflow_total(self):
        source="fn main() { print(sumSquares(argInts())); }"
        x=self.execute(source,[3000000000,1])
        self.assertEqual(x.stdout,"9000000000000000001\n")
        y=self.execute(source,[3000000000,3000000000])
        self.assertNotEqual(y.returncode,0)
    def test_fused_kernel_differential_boundaries(self):
        import random
        rng=random.Random(510)
        with tempfile.TemporaryDirectory() as d:
            p=build_native("fn main() { print(sumSquares(argInts())); }", Path(d)/"prog", cxx=CXX)
            cases=[[-9223372036854775808], [9223372036854775807],[-3037000499],
                   [3037000499,1], [3037000499,3037000499], [3000000000,1], [0]*100]
            cases.extend([[rng.randint(-3_000_000_000,3_000_000_000) for _ in range(rng.randint(0,8))] for _ in range(80)])
            for xs in cases:
                expected=sum(x*x for x in xs)
                r=subprocess.run([str(p),*map(str,xs)],capture_output=True,text=True,timeout=5)
                if expected>(1<<63)-1:
                    self.assertNotEqual(r.returncode,0,xs)
                else:
                    self.assertEqual(r.returncode,0,(xs,r.stderr))
                    self.assertEqual(r.stdout,f"{expected}\n")
    def test_short_circuit_and_eval_order(self):
        source="""fn trace(n:Int)->Int { print(n); return n; }
          fn main() { print(trace(2)+trace(3)); print(false && trace(7)==1); }"""
        result=self.execute(source)
        self.assertEqual(result.stdout,"2\n3\n5\nfalse\n")
    def test_checked_arithmetic(self):
        result=self.execute("fn main() { let x=argInt(0); print(x+1); }",[9223372036854775807])
        self.assertNotEqual(result.returncode,0)
        self.assertIn("overflow",result.stderr)
        result=self.execute("fn main() { print(-7 % 3); print(7 % -3); }")
        self.assertEqual(result.stdout,"2\n-2\n")
    def test_prohibited_capabilities(self):
        for source in ["fn main() { print(untrusted(\"secret\")); }",
                       "fn main() { let x=1; x=2; }"]:
            with self.assertRaises(VantaError):emit_cpp(source)
