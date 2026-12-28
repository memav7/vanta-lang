"""Reproducible checked numeric kernel comparison, including Java source launch."""
import json
import shutil
import statistics
import struct
import subprocess
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]

def main():
    data=json.loads(subprocess.check_output([sys.executable,str(ROOT/"benchmarks/p0_llvm_numeric.py")],text=True))
    java=shutil.which("java")
    if java:
        try:
            output=subprocess.check_output([java,str(ROOT/"benchmarks/P0NumericJava.java"),str(data["input"])],text=True,timeout=120).splitlines()
        except (subprocess.SubprocessError,OSError) as exc:
            data["java"]="not measured: source launch failed: "+str(exc)
        else:
            a,b=output[0].split()
            assert int(a)==data["workloads"]["callSum"]["checksum"]
            assert b==struct.pack("!d",data["workloads"]["floatFold"]["checksum"]).hex()
            samples=list(zip(*(map(int,row.split()) for row in output[1:])))
            assert len(samples)==2 and all(len(row)==9 for row in samples)
            for name,times in zip(("callSum","floatFold"),samples):
                result=data["workloads"][name]
                ms=[n/1e6 for n in times]
                result["samples_ms"]["java"]=ms
                result["median_ms"]["java"]=statistics.median(ms)
            data["java"]=subprocess.check_output([java,"-version"],stderr=subprocess.STDOUT,text=True).splitlines()[0]
            data["java_note"]="100 warmup iterations (varying n), 9 timed calls using System.nanoTime in a separate JVM; source launch and startup excluded; exact Int and binary64 result checks. Java has no guest fuel or allocation enforcement; warmup and timing boundaries differ from Python-embedded references."
    else:data["java"]="not measured: java absent"
    go=shutil.which("go")
    probe=subprocess.run([go,"version"],capture_output=True,text=True) if go else None
    data["go"]="not measured: Go compiler unavailable" if not probe or probe.returncode or not probe.stdout.startswith("go version ") else "not included"
    print(json.dumps(data,indent=2))
if __name__=="__main__":main()
