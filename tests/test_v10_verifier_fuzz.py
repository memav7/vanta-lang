"""Deterministic mutation smoke test; not exhaustive fuzzing or certification."""
import random,subprocess,tempfile,unittest
from pathlib import Path
from vanta.bytecode import compile_source
ROOT=Path(__file__).resolve().parents[1];VM=ROOT/'runtime/build/vvm'
@unittest.skipUnless(VM.is_file(),"build native VM")
class VerifierMutation(unittest.TestCase):
    def test_mutated_artifacts(self):
        rng=random.Random(103)
        original=compile_source('fn f(x:Int)->Int {if x<5 {return x+1;} else{return x*2;}} fn main(){print(f(3));}').encode()
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'mutation.vbc'
            for i in range(120):
                buf=bytearray(original)
                for _ in range(1+i%4):
                    pos=rng.randrange(len(buf))
                    if i%3==0:buf[pos]=rng.randrange(256)
                    elif i%3==1:del buf[pos]
                    else:buf[pos:pos]=bytes([rng.randrange(32,127)])
                p.write_bytes(buf)
                result=subprocess.run([str(VM),'verify',str(p)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=2)
                self.assertIn(result.returncode,(0,1),f"mutation {i}: {result.returncode}")
