import unittest,os
from pathlib import Path
from vanta.bytecode import compile_source
from vanta.isolation import run_isolated,IsolatedFailure,FailureCode
ROOT=Path(__file__).resolve().parents[1]
@unittest.skipUnless(os.name=="posix" and (ROOT/"runtime/build/vvm").exists(),"native POSIX VM required")
class ProcessContainment(unittest.TestCase):
    def run_source(self,src,**kwargs):
        return run_isolated(compile_source(src).encode(),**kwargs)
    def test_output(self):
        self.assertEqual(self.run_source('fn main(){print(2+3);}').stdout,"5\n")
    def test_malformed_and_budget(self):
        for artifact in (b"garbage",compile_source('fn main(){while true {}}').encode()):
            with self.assertRaises(IsolatedFailure) as e:run_isolated(artifact,steps=1000)
            self.assertEqual(e.exception.code,FailureCode.REJECTED)
    def test_output_limit(self):
        with self.assertRaises(IsolatedFailure) as e:self.run_source('fn main(){var i=0;while i<1000 {print(1234567);i=i+1;}}',output_bytes=100)
        self.assertEqual(e.exception.code,FailureCode.OUTPUT_LIMIT)
