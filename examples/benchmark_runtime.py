"""Compare end-to-end elapsed time on a deterministic example; not a production benchmark."""
import io
import statistics
import subprocess
import tempfile
import time
from pathlib import Path
from vanta.bytecode import compile_source
from vanta.lang import run

ROOT=Path(__file__).resolve().parents[1]
SRC=ROOT/"examples"/"runtime_stress.vanta"
VM=ROOT/"runtime"/"build"/"vvm"

def main():
    source=SRC.read_text()
    out=io.StringIO()
    run(source,output=out,max_steps=1_000_000)
    expected=out.getvalue()
    with tempfile.TemporaryDirectory() as t:
        artifact=Path(t)/"bench.vbc"
        artifact.write_text(compile_source(source))
        interpreter=[]
        native=[]
        # Same process-level measurement boundary (no compiler time for VM).
        import sys
        for _ in range(5):
            start=time.perf_counter()
            py=subprocess.run([sys.executable,"-m","vanta","run",str(SRC),"--max-steps","1000000"],cwd=ROOT,text=True,capture_output=True,check=True,timeout=20)
            interpreter.append((time.perf_counter()-start)*1000)
            start=time.perf_counter()
            cpp=subprocess.run([str(VM),"run",str(artifact),"--max-steps","1000000"],text=True,capture_output=True,check=True,timeout=20)
            native.append((time.perf_counter()-start)*1000)
            assert py.stdout==cpp.stdout==expected
        print("Workload: 10,000 integer-loop iterations; verified output =",expected.strip())
        print("AST process ms:", ", ".join(f"{x:.2f}" for x in interpreter))
        print("VVM process ms:", ", ".join(f"{x:.2f}" for x in native))
        print(f"AST median: {statistics.median(interpreter):.2f} ms")
        print(f"VVM median: {statistics.median(native):.2f} ms")
        print("Includes process startup; VM uses precompiled bytecode. No production performance claim.")

if __name__=="__main__":
    main()
