"""Matched warm scalar VM/LLVM pilot; compilation excluded from timed samples."""
import json
import platform
import random
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from vanta.bytecode import compile_source
from vanta.embed import Program, Limits
from vanta.llvm_scalar import Kernel, build_shared, llvm_library

def main():
    source=(ROOT/"examples/p0_llvm_scalar.vanta").read_text()
    n=100_000; fuel=10_000_000; expected=n*(n-1)//2
    samples={"vm":[],"llvm":[]}
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/"kernel.so"
        start=time.perf_counter_ns()
        build_shared(source,"sumTo",path)
        compile_ms=(time.perf_counter_ns()-start)/1e6
        kernel=Kernel(path,1)
        with Program(compile_source(source).encode()) as vm:
            calls={"vm":lambda:vm.invoke("sumTo",n,limits=Limits(steps=fuel)).value,
                   "llvm":lambda:kernel.invoke(n,steps=fuel)}
            for call in calls.values():
                for _ in range(3): assert call()==expected
            rng=random.Random(42)
            for _ in range(9):
                order=list(calls);rng.shuffle(order)
                for name in order:
                    start=time.perf_counter_ns()
                    result=calls[name]()
                    samples[name].append((time.perf_counter_ns()-start)/1e6)
                    assert result==expected
    med={k:statistics.median(v) for k,v in samples.items()}
    print(json.dumps({"platform":platform.platform(),"llvm":llvm_library(),
        "input":n,"steps":fuel,"checksum":expected,"compile_ms":compile_ms,
        "samples_ms":samples,"median_ms":med,"speedup":med["vm"]/med["llvm"],
        "note":"Warm Python embedding calls, shared host, one checked scalar loop; compilation excluded."},indent=2))
if __name__=="__main__":main()
