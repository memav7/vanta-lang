"""Compare hot scalar C ABI invocations through Python wrapper across libraries.

Both libraries should be built with identical compiler flags. Prepare/load cost
is separately timed, warmups excluded, same bytecode and checksum per trial.
Unused function bodies intentionally stress whole-program re-verification in
the old implementation; the hot call itself contains just two loads and add.
"""
import argparse
import json
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from vanta.embed import Program, Limits


def artifact(funcs, body_pairs):
    # 4*N+2 instructions per cold function; no source compiler dependency.
    lines=["VANTA-BC 2","FUNC main 0 0 Unit","PUSHU","RET","END",
           "FUNC hot 1 1 Int Int","LOAD 0","PUSHI 7","ADD","RET","END"]
    for i in range(funcs):
        lines += [f"FUNC cold{i} 0 0 Unit"]
        lines += ["PUSHI 1","PUSHI 2","ADD","POP"]*body_pairs
        lines += ["PUSHU","RET","END"]
    return ("\n".join(lines+["DONE"])+"\n").encode("ascii")


def run(path, bytecode, rounds, calls):
    loads, hot = [], []
    limits=Limits(steps=100)
    for _ in range(rounds):
        t=perf_counter_ns()
        with Program(bytecode, library=path) as p:
            loads.append((perf_counter_ns()-t)/1e6)
            assert p.invoke("hot", 0, limits=limits).value == 7
            t=perf_counter_ns()
            checksum=sum(p.invoke("hot", i, limits=limits).value for i in range(calls))
            hot.append((perf_counter_ns()-t)/1000/calls)
        assert checksum == calls*(calls-1)//2+7*calls
    return {"load_ms":median(loads),"hot_us":median(hot),"load_samples_ms":loads,"hot_samples_us":hot,"checksum":checksum}


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--before",required=True,type=Path)
    p.add_argument("--after",required=True,type=Path)
    p.add_argument("--rounds",type=int,default=7)
    p.add_argument("--calls",type=int,default=200)
    p.add_argument("--functions",type=int,default=96)
    p.add_argument("--pairs",type=int,default=24)
    args=p.parse_args()
    bytecode=artifact(args.functions,args.pairs)
    r={"artifact_bytes":len(bytecode),"cold_functions":args.functions,
       "cold_body_quads":args.pairs,"rounds":args.rounds,"calls_per_round":args.calls}
    for key, path in [("before",args.before),("after",args.after)]:
        r[key]=run(path.resolve(),bytecode,args.rounds,args.calls)
    r["speedup"]=r["before"]["hot_us"]/r["after"]["hot_us"]
    print(json.dumps(r,indent=2))


if __name__=="__main__":
    main()
