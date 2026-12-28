#!/usr/bin/env python3
"""Run every unittest module in isolated bounded subprocesses.

The normal make test target remains supported. This opt-in runner reduces
wall-clock time when many independent AOT/LLVM tests compile artifacts in
temporary directories. It never treats a timed-out or missing summary as pass.
"""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]

def run_module(path,logs,timeout):
    start=time.monotonic()
    log=logs/(path.stem+".log")
    with log.open("w",encoding="utf-8") as output:
        proc=subprocess.Popen(
            [sys.executable,"-m","unittest","discover","-s","tests","-p",path.name,"-v"],
            cwd=ROOT,stdout=output,stderr=subprocess.STDOUT,start_new_session=(os.name=="posix"))
        try:
            exit_code=proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            # Kill the module's compiler/test descendants as well as its driver.
            if os.name=="posix":
                try:os.killpg(proc.pid,signal.SIGKILL)
                except ProcessLookupError:pass
            else:proc.kill()
            proc.wait()
            exit_code=124
    result=log.read_text(encoding="utf-8",errors="replace")
    ran=re.findall(r"^Ran (\d+) tests? in ",result,re.M)
    status=re.findall(r"^(OK|FAILED)(?: \(([^)]*)\))?\s*$",result,re.M)
    # Only one summary from the one requested module is valid.
    if len(ran)!=1 or len(status)!=1 or int(ran[0])==0:
        exit_code=exit_code or 1
    details=status[0][1] if len(status)==1 else ""
    skipped=re.search(r"\bskipped=(\d+)",details)
    ok=exit_code==0 and len(status)==1 and status[0][0]=="OK"
    return {"module":path.name,"tests":int(ran[0]) if len(ran)==1 else 0,
            "skipped":int(skipped.group(1)) if skipped else 0,"passed":ok,
            "exit":exit_code,"seconds":round(time.monotonic()-start,2),"log":str(log.relative_to(ROOT))}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--jobs",type=int,default=min(4,os.cpu_count() or 1))
    p.add_argument("--timeout",type=int,default=240,help="per-module timeout in seconds")
    opts=p.parse_args()
    if not 1<=opts.jobs<=8 or not 10<=opts.timeout<=1800:
        p.error("jobs must be 1..8, timeout 10..1800")
    native=ROOT/"runtime"/"build"
    if not (native/"vvm").is_file() or not any((native/name).is_file() for name in ("libvanta_embed.so","libvanta_embed.dylib")):
        p.error("build runtime and embedding library before running regression shards")
    tests=sorted((ROOT/"tests").glob("test_*.py"))
    if not tests:p.error("no test modules found")
    logs=ROOT/"runtime"/"build"/"test-shards";logs.mkdir(parents=True,exist_ok=True)
    start=time.monotonic();results=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=opts.jobs) as pool:
        work=[pool.submit(run_module,path,logs,opts.timeout) for path in tests]
        for future in concurrent.futures.as_completed(work):
            row=future.result();results.append(row)
            print(f"{row['module']}: {'PASS' if row['passed'] else 'FAIL'} ({row['tests']} tests, {row['skipped']} skipped, {row['seconds']}s)",flush=True)
    summary={"modules":len(results),"tests":sum(x["tests"] for x in results),
        "skipped":sum(x["skipped"] for x in results),"failed_modules":[x["module"] for x in results if not x["passed"]],
        "wall_seconds":round(time.monotonic()-start,2),"results":sorted(results,key=lambda x:x["module"])}
    (logs/"summary.json").write_text(json.dumps(summary,indent=2)+"\n")
    print(json.dumps({k:v for k,v in summary.items() if k!="results"}),flush=True)
    return int(bool(summary["failed_modules"]))
if __name__=="__main__":raise SystemExit(main())
