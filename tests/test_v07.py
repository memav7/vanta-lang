import io
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from vanta.__main__ import native_library
from vanta.aot import build_native
from vanta.lang import run
from vanta.bytecode import compile_source
from vanta.data import PackedInts, packed_dot, packed_vector_add

ROOT=Path(__file__).resolve().parents[1]
VM=ROOT/'runtime/build/vvm'
SOURCE=(ROOT/'examples/v07_simd.vanta').read_text()

class VectorV7(unittest.TestCase):
    def test_reference(self):
        a=PackedInts.from_values([-128,127,2,3,4])
        b=PackedInts.from_values([3,4,-5,6,7])
        self.assertEqual(packed_dot(a,b),160)
        self.assertEqual(packed_vector_add(a,b).width,2)
        with self.assertRaises(Exception):
            packed_dot(a,PackedInts.from_values([1]))
        with self.assertRaises(Exception):
            packed_vector_add(PackedInts.from_values([2**63-1]),PackedInts.from_values([1]))
    @unittest.skipUnless(VM.exists(),'build native VM')
    def test_three_engine_equivalence(self):
        out=io.StringIO()
        run(SOURCE,natives=native_library(),output=out)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'v.vbc';p.write_text(compile_source(SOURCE))
            result=subprocess.run([str(VM),'run',str(p)],capture_output=True,text=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(result.stdout,out.getvalue())
            if shutil.which('g++') or shutil.which('c++'):
                native=build_native(SOURCE,Path(d)/'native')
                result=subprocess.run([str(native)],capture_output=True,text=True,timeout=10)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertEqual(result.stdout,out.getvalue())
