"""Matched stack/register packed and gzip data workloads, separate process RSS."""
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

N=2048
VALUES=[(i*17)%511-255 for i in range(N)]
EXPECTED=sum(v*v for v in VALUES)
FUEL=2_000_000
SOURCE=(
    "fn input()->List[Int]{return ["+",".join(map(str,VALUES))+"];}"
    "fn numeric()->Int{return packedVectorSumSquares(packInts(input()));}"
    "fn compressed()->Int{let packed=packInts(input());let wire=packedSerialize(packed);"
    "let zipped=gzipCompress(wire,1);let decoded=gzipDecompress(zipped,1000000);"
    "return packedVectorSumSquares(packedDeserialize(decoded));} fn main(){}"
)

def child(engine,entry,artifact):
    options={"engine":"register","entrypoint":entry} if engine=="register" else {}
    times=[]
    with Program(Path(artifact).read_bytes(),**options) as program:
        def call():return program.invoke(entry,limits=Limits(steps=FUEL)).value
        assert call()==EXPECTED
        for _ in range(7):
            start=time.perf_counter_ns()
            assert call()==EXPECTED
            times.append((time.perf_counter_ns()-start)/1e6)
    if sys.platform=="linux":
        rss=int(next(x for x in Path("/proc/self/status").read_text().splitlines() if x.startswith("VmHWM:")).split()[1])
    else:
        rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if sys.platform=="darwin":rss/=1024
    print(json.dumps({"peak_rss_kib":rss,"samples_ms":times,"checksum":EXPECTED}))

def main():
    results={}
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/"data.vbc";path.write_text(compile_source(SOURCE))
        for entry in ("numeric","compressed"):
            results[entry]={}
            for engine in ("vm","register"):
                samples=[json.loads(subprocess.check_output([sys.executable,__file__,"--child",engine,entry,str(path)],text=True)) for _ in range(3)]
                results[entry][engine]={"median_peak_rss_kib":statistics.median(x["peak_rss_kib"] for x in samples),
                    "median_ms":statistics.median(t for x in samples for t in x["samples_ms"]),"process_samples":samples}
    print(json.dumps({"platform":platform.platform(),"input_items":N,"fuel":FUEL,"checksum":EXPECTED,"results":results,
        "note":"Same verified bytecode and equal checked result. Separate Python process per sample (3 per variant, 1 warmup + 7 timed calls). Peak RSS includes Python and loaded libraries; allocation accounting differs. Compilation and startup excluded, shared host; no general performance claim."},indent=2))
if __name__=="__main__":
    if len(sys.argv)>1:child(sys.argv[2],sys.argv[3],sys.argv[4])
    else:main()
