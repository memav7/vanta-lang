"""Compile verified examples and measure two in-process native scalar runtimes."""
import json, platform, subprocess, sys, tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from vanta.bytecode import compile_source
def main():
    with tempfile.TemporaryDirectory() as d:
        temp=Path(d);bench=temp/"bench"
        flags=["-std=c++17","-O2","-pthread"]
        subprocess.run(["c++",*flags,"-I",str(ROOT/"runtime"),
            str(ROOT/"benchmarks/p0_register_scalar.cpp"),str(ROOT/"runtime/verify.cpp"),
            str(ROOT/"runtime/execute.cpp"),"-lz","-lzstd","-o",str(bench)],check=True)
        results={}
        for name,example in [("sumTo","p0_llvm_scalar.vanta"),("callSum","p0_llvm_numeric.vanta")]:
            bc=temp/(name+".vbc")
            bc.write_text(compile_source((ROOT/"examples"/example).read_text()))
            results[name]=json.loads(subprocess.check_output([str(bench),str(bc),name],text=True))
        print(json.dumps({"platform":platform.platform(),"compiler":subprocess.check_output(["c++","--version"],text=True).splitlines()[0],
            "flags":flags,"note":"3 warmups then 9 shuffled same-process repetitions; preparation excluded; shared host; distinct allocation policies.","workloads":results},indent=2))
if __name__=="__main__":main()
