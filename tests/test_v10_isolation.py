import unittest,os,sys,platform
from pathlib import Path
from vanta.bytecode import compile_source
from vanta.isolation import run_isolated,IsolatedFailure,FailureCode
ROOT=Path(__file__).resolve().parents[1]
STRICT_SUPPORTED = sys.platform.startswith("linux") and sys.byteorder == "little" and platform.machine().lower() in ("x86_64", "aarch64")
@unittest.skipUnless(os.name=="posix" and (ROOT/"runtime/build/vvm").exists(),"native POSIX VM required")
class ProcessContainment(unittest.TestCase):
    def run_source(self,src,**kwargs):
        kwargs.setdefault("strict",STRICT_SUPPORTED)
        return run_isolated(compile_source(src).encode(),**kwargs)
    def test_output(self):
        self.assertEqual(self.run_source('fn main(){print(2+3);}').stdout,"5\n")
    def test_malformed_and_budget(self):
        for artifact in (b"garbage",compile_source('fn main(){while true {}}').encode()):
            with self.assertRaises(IsolatedFailure) as e:run_isolated(artifact,steps=1000,strict=STRICT_SUPPORTED)
            self.assertEqual(e.exception.code,FailureCode.REJECTED)
    def test_output_limit(self):
        with self.assertRaises(IsolatedFailure) as e:self.run_source('fn main(){var i=0;while i<1000 {print(1234567);i=i+1;}}',output_bytes=100)
        self.assertEqual(e.exception.code,FailureCode.OUTPUT_LIMIT)
    def test_strict_policy_default_or_fail_closed(self):
        artifact=compile_source('fn main(){print(42);}').encode()
        if STRICT_SUPPORTED:
            self.assertEqual(run_isolated(artifact).stdout,"42\n")
        else:
            with self.assertRaises(IsolatedFailure) as e:
                run_isolated(artifact)
            self.assertEqual(e.exception.code,FailureCode.POLICY_UNAVAILABLE)
        self.assertEqual(run_isolated(artifact,strict=False).stdout,"42\n")
    def test_native_examples_and_parallel_kernel(self):
        example=(ROOT/"examples/v07_simd.vanta").read_text()
        self.assertEqual(self.run_source(example,timeout=4).stdout,"8\n32542\n160\n[-125, 131, -3, 9, 11]\n8\n")
        # Exceed native work-pool threshold; workers inherit the Linux filter.
        items=",".join(["2"]*16500)
        source='fn main(){let a=parallelSquares(['+items+']);print(a[0]);print(a[16499]);}'
        self.assertEqual(self.run_source(source,steps=5_000_000,timeout=4,process_mib=512).stdout,"4\n4\n")
