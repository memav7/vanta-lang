import io,random,subprocess,tempfile,unittest
from pathlib import Path
from vanta.lang import run,VantaError
from vanta.aot import build_native
from vanta.bytecode import compile_source
from vanta.__main__ import native_library
ROOT=Path(__file__).resolve().parents[1]
VM=ROOT/'runtime/build/vvm'
class NumericParityV8(unittest.TestCase):
    def compare(self,source):
        out=io.StringIO();run(source,natives=native_library(),output=out)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'p.vbc';p.write_text(compile_source(source))
            vm=subprocess.run([str(VM),'run',str(p)],capture_output=True,text=True,timeout=15)
            self.assertEqual(vm.returncode,0,vm.stderr)
            self.assertEqual(vm.stdout,out.getvalue())
            exe=build_native(source,Path(d)/'p')
            aot=subprocess.run([str(exe)],capture_output=True,text=True,timeout=10)
            self.assertEqual(aot.returncode,0,aot.stderr)
            self.assertEqual(aot.stdout,out.getvalue())
    def test_sorted_float(self):
        self.compare((ROOT/'examples/v08_numeric.vanta').read_text())
    def test_exact_division(self):
        rng=random.Random(819)
        pairs=[(0,-3),(-2**63,-1),(2**63-1,3),(-2**63,2**63-1)]+[(rng.randrange(-2**63,2**63),rng.randrange(1,2**63)*rng.choice([-1,1])) for i in range(75)]
        self.compare('fn main(){'+''.join(f'print(({a})/({b}));' for a,b in pairs)+'}')
    def test_sorted_reject(self):
        s='fn main(){let xs=sortedInts([2,1]); print(sortedSearch(xs,1));}'
        with self.assertRaises(VantaError):run(s,natives=native_library(),output=io.StringIO())
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'p.vbc';p.write_text(compile_source(s))
            self.assertNotEqual(subprocess.run([str(VM),'run',str(p)],capture_output=True).returncode,0)
    def test_float_nonfinite(self):
        src='fn main(){print(1e308*1e308);}'
        with self.assertRaises(VantaError):run(src,natives=native_library(),output=io.StringIO())
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'p.vbc';p.write_text(compile_source(src))
            self.assertNotEqual(subprocess.run([str(VM),'run',str(p)],capture_output=True).returncode,0)
            exe=build_native(src,Path(d)/'p')
            self.assertNotEqual(subprocess.run([str(exe)],capture_output=True).returncode,0)
    def test_zstd_three_engines(self):
        try:import zstandard
        except ImportError:self.skipTest("optional zstandard not installed")
        self.compare('fn main(){let x=bytesFromHex("ff0001aabb");print(bytesToHex(zstdDecompress(zstdCompress(x,3),5)));}')
