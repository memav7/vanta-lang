"""Optional POSIX process containment for the native compute VM.

No network/syscall sandbox: deploy with a dedicated UID, filesystem/network
restriction and OS/container policy when executing untrusted tenant code.
Never pass secrets in CLI, environment, or input bytecode. The launcher is a
separate process (does not use unsafe preexec_fn in a multithreaded host).
"""
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
import os,signal,subprocess,sys,tempfile

class FailureCode(str,Enum):
    REJECTED="rejected"
    TIMEOUT="timeout"
    OUTPUT_LIMIT="output_limit"
    LAUNCH_FAILED="launch_failed"

class IsolatedFailure(RuntimeError):
    def __init__(self,code:FailureCode):
        self.code=code
        super().__init__("isolated execution "+code.value)

@dataclass(frozen=True,slots=True)
class IsolatedResult:
    stdout:str

def run_isolated(bytecode:bytes,*,executable=None,timeout:float=2,steps:int=1_000_000,
                 allocation_mib:int=64,process_mib:int=256,output_bytes:int=1_000_000):
    if os.name!="posix":raise NotImplementedError("POSIX isolation launcher required")
    if type(bytecode) is not bytes or not 1<=len(bytecode)<=4*1024*1024:raise ValueError("invalid bytecode size")
    if type(timeout) not in (float,int) or not .05<=timeout<=30:raise ValueError("invalid timeout")
    if any(type(v) is not int or not lo<=v<=hi for v,lo,hi in (
        (steps,1,100_000_000),(allocation_mib,1,256),(process_mib,64,1024),(output_bytes,1,1_000_000))):
        raise ValueError("invalid isolation limit")
    if executable is None:executable=Path(__file__).resolve().parents[1]/"runtime/build/vvm"
    vm=Path(executable).resolve()
    launcher=Path(__file__).resolve().with_name("_isolation_child.py")
    if not vm.is_file() or not os.access(vm,os.X_OK):raise IsolatedFailure(FailureCode.LAUNCH_FAILED)
    # No inherited application secrets. Dedicated temporary directory contains
    # only verified-size input and bounded output files.
    env={"PATH":"/usr/bin:/bin","LANG":"C","LC_ALL":"C"}
    with tempfile.TemporaryDirectory(prefix="vanta-") as tmp:
        root=Path(tmp);artifact=root/"program.vbc";artifact.write_bytes(bytecode)
        with (root/"stdout").open("w+b") as stdout,(root/"stderr").open("w+b") as stderr:
            args=[sys.executable,"-I",str(launcher),str(vm),str(artifact),str(timeout),str(steps),
                  str(allocation_mib),str(process_mib),str(output_bytes)]
            try:
                proc=subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=stdout,stderr=stderr,
                                      env=env,cwd=root,start_new_session=True,close_fds=True)
            except OSError:raise IsolatedFailure(FailureCode.LAUNCH_FAILED) from None
            try:status=proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:os.killpg(proc.pid,signal.SIGKILL)
                except ProcessLookupError:pass
                proc.wait()
                raise IsolatedFailure(FailureCode.TIMEOUT) from None
            # If child reached file cap, fail closed even if it returned an exit
            # status; no partial data returned and no guest diagnostics exposed.
            outsize=os.fstat(stdout.fileno()).st_size
            if status!=0:
                if outsize>=output_bytes or status==-signal.SIGXFSZ:
                    raise IsolatedFailure(FailureCode.OUTPUT_LIMIT)
                raise IsolatedFailure(FailureCode.REJECTED)
            if outsize>output_bytes:raise IsolatedFailure(FailureCode.OUTPUT_LIMIT)
            stdout.seek(0)
            try:return IsolatedResult(stdout.read(output_bytes+1).decode("utf-8","strict"))
            except UnicodeError:raise IsolatedFailure(FailureCode.REJECTED) from None
