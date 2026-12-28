"""Process-isolated RSS and warm latency for the same internal-list workload."""
import json
import platform
import resource
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from vanta.bytecode import compile_source
from vanta.embed import Program, Limits
from vanta.llvm_scalar import Kernel, build_shared

SOURCE="""
fn build(n:Int)->List[List[Int]]{return [[n,n+1],[n+2,n+3]];}
fn total(n:Int)->Int{
  var i=0;var s=0;
  while i<n {let a=build(i);s=s+a[0][1]+a[1][1];i=i+1;}
  return s;
}
fn main(){}
"""
N=4000
FUEL=2_000_000
EXPECTED=N*(N-1)+4*N

def child(engine,folder):
    # Fully separate processes avoid RSS high-water contamination by previous
    # compiler and interpreter invocations. All load precompiled artifacts.
    folder=Path(folder)
    times=[]
    def measure(call):
        assert call()==EXPECTED
        for _ in range(5):
            start=time.perf_counter_ns()
            assert call()==EXPECTED
            times.append((time.perf_counter_ns()-start)/1e6)
    if engine=="llvm":
        kernel=Kernel(folder/"kernel.so",1)
        measure(lambda:kernel.invoke(N,steps=FUEL))
    else:
        options={"engine":"register","entrypoint":"total"} if engine=="register" else {}
        with Program((folder/"list.vbc").read_bytes(),**options) as program:
            measure(lambda:program.invoke("total",N,limits=Limits(steps=FUEL)).value)
    if sys.platform=="linux":
        # /proc mm high-water is process-specific after exec. getrusage can
        # retain a parent's pre-exec high-water RSS.
        rss=int(next(line for line in Path("/proc/self/status").read_text().splitlines() if line.startswith("VmHWM:")).split()[1])
    else:
        rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if sys.platform=="darwin":rss/=1024
    print(json.dumps({"checksum":EXPECTED,"peak_rss_kib":rss,"samples_ms":times}))

def main():
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp)
        (folder/"list.vbc").write_text(compile_source(SOURCE))
        build_shared(SOURCE,"total",folder/"kernel.so")
        results={}
        for engine in ("vm","register","llvm"):
            samples=[json.loads(subprocess.check_output([sys.executable,__file__,"--child",engine,tmp],text=True)) for _ in range(3)]
            results[engine]={"median_peak_rss_kib":statistics.median(s["peak_rss_kib"] for s in samples),
                "median_ms":statistics.median(t for s in samples for t in s["samples_ms"]),"process_samples":samples}
        print(json.dumps({"platform":platform.platform(),"input":N,"fuel":FUEL,"checksum":EXPECTED,
              "results":results,"note":"Three separate Python processes per engine, one warmup and five timed calls each. Peak process RSS includes Python, dynamically loaded runtime and allocator, not just guest allocations. Compilation excluded. Guest allocation meters differ, so no exact memory budget equivalence. Shared host; not a general performance guarantee."},indent=2))
if __name__=="__main__":
    if len(sys.argv)>1:child(sys.argv[2],sys.argv[3])
    else:main()
