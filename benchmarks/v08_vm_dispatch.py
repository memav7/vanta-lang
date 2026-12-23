"""Same VBC 2 scalar loop on two native VM builds (including process startup).
Example: python3 benchmarks/v08_vm_dispatch.py --baseline /path/v07/vvm --candidate runtime/build/vvm
"""
import argparse
import json
from pathlib import Path
import platform
import random
import statistics
import subprocess
import tempfile
import time

PROGRAM = """VANTA-BC 2
FUNC main 0 1 Unit
PUSHI 0
STORE 0
LOAD 0
PUSHI 1
ADD
STORE 0
LOAD 0
PUSHI 250000
LT
JT 2
LOAD 0
PRINT
RET
END
DONE
"""

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--baseline",type=Path,required=True)
    ap.add_argument("--candidate",type=Path,default=Path("runtime/build/vvm"))
    ap.add_argument("--rounds",type=int,default=15)
    ap.add_argument("--output",type=Path,default=Path("benchmarks/v08-vm-dispatch-results.json"))
    args=ap.parse_args()
    if not 3<=args.rounds<=101:ap.error("rounds must be 3..101")
    engines={"v0.7":args.baseline.resolve(),"v0.8":args.candidate.resolve()}
    results={key:[] for key in engines}
    rng=random.Random(8)
    with tempfile.TemporaryDirectory() as d:
        bc=Path(d)/"loop.vbc";bc.write_text(PROGRAM)
        def run(name):
            start=time.perf_counter_ns()
            p=subprocess.run([str(engines[name]),"run",str(bc),"--max-steps","10000000"],
                capture_output=True,check=True,timeout=20)
            elapsed=(time.perf_counter_ns()-start)/1e6
            if p.stdout!=b"250000\n":raise ValueError("checksum mismatch")
            return elapsed
        for name in engines:run(name)
        for _ in range(args.rounds):
            seq=list(engines);rng.shuffle(seq)
            for name in seq:results[name].append(run(name))
    report={"workload":"250000 integer loop iterations, same VBC2. Wall clock includes startup, verification, and execution.",
            "platform":platform.platform(),"rounds":args.rounds,"checksum":250000,
            "results":{k:{"median_ms":statistics.median(v),"samples_ms":v} for k,v in results.items()}}
    report["speedup"]=report["results"]["v0.7"]["median_ms"]/report["results"]["v0.8"]["median_ms"]
    args.output.write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report,indent=2))
if __name__=="__main__":main()
