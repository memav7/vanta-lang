"""Resource-limited native VM subprocess with strict Linux syscall policy.

Strict mode is fail-closed; resource-only mode requires explicit opt-out and
trusted workloads. Non-Linux trusted mode has no OS address-space cap;
process_mib applies only on Linux. Use dedicated UID/container/cgroup policy as additional
tenant isolation. The selected native executable must be a trusted compatible
VVM. No credentials in CLI, environment, or guest bytes.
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
    POLICY_UNAVAILABLE="policy_unavailable"

class IsolatedFailure(RuntimeError):
    def __init__(self,code:FailureCode):
        self.code=code
        super().__init__("isolated execution "+code.value)

@dataclass(frozen=True,slots=True)
class IsolatedResult:
    stdout:str

def _validate_launch(bytecode,executable,timeout,steps,allocation_mib,process_mib,output_bytes,strict):
    if os.name!="posix":raise NotImplementedError("POSIX isolation launcher required")
    if type(bytecode) is not bytes or not 1<=len(bytecode)<=4*1024*1024:raise ValueError("invalid bytecode size")
    if type(timeout) not in (float,int) or not .05<=timeout<=30:raise ValueError("invalid timeout")
    if type(strict) is not bool:raise ValueError("strict must be bool")
    if strict and not sys.platform.startswith("linux"):
        raise IsolatedFailure(FailureCode.POLICY_UNAVAILABLE)
    if any(type(v) is not int or not lo<=v<=hi for v,lo,hi in (
        (steps,1,100_000_000),(allocation_mib,1,256),(process_mib,64,1024),(output_bytes,1,1_000_000))):
        raise ValueError("invalid isolation limit")
    if executable is None:executable=Path(__file__).resolve().parents[1]/"runtime/build/vvm"
    vm=Path(executable).resolve()
    launcher=Path(__file__).resolve().with_name("_isolation_child.py")
    if not vm.is_file() or not os.access(vm,os.X_OK):raise IsolatedFailure(FailureCode.LAUNCH_FAILED)
    return vm,launcher

def _isolated_result(status,stdout,output_bytes,strict):
    outsize=os.fstat(stdout.fileno()).st_size
    if status!=0:
        if strict and status==125:raise IsolatedFailure(FailureCode.POLICY_UNAVAILABLE)
        if status==125:raise IsolatedFailure(FailureCode.LAUNCH_FAILED)
        if outsize>=output_bytes or status==-signal.SIGXFSZ:
            raise IsolatedFailure(FailureCode.OUTPUT_LIMIT)
        raise IsolatedFailure(FailureCode.REJECTED)
    if outsize>output_bytes:raise IsolatedFailure(FailureCode.OUTPUT_LIMIT)
    stdout.seek(0)
    try:return IsolatedResult(stdout.read(output_bytes+1).decode("utf-8","strict"))
    except UnicodeError:raise IsolatedFailure(FailureCode.REJECTED) from None

def run_isolated(bytecode:bytes,*,executable=None,timeout:float=2,steps:int=1_000_000,
                 allocation_mib:int=64,process_mib:int=256,output_bytes:int=1_000_000,
                 strict:bool=True):
    vm,launcher=_validate_launch(bytecode,executable,timeout,steps,allocation_mib,process_mib,output_bytes,strict)
    # No inherited application secrets. Dedicated temporary directory contains
    # only verified-size input and bounded output files.
    env={"PATH":"/usr/bin:/bin","LANG":"C","LC_ALL":"C"}
    with tempfile.TemporaryDirectory(prefix="vanta-") as tmp:
        root=Path(tmp);artifact=root/"program.vbc";artifact.write_bytes(bytecode)
        with (root/"stdout").open("w+b") as stdout,(root/"stderr").open("w+b") as stderr:
            args=[sys.executable,"-I",str(launcher),str(vm),str(artifact),str(timeout),str(steps),
                  str(allocation_mib),str(process_mib),str(output_bytes),"strict" if strict else "trusted"]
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
            except BaseException:
                # Cancellation of the waiting host must not leave a detached
                # guest consuming resources after its temporary directory ends.
                try:os.killpg(proc.pid,signal.SIGKILL)
                except ProcessLookupError:pass
                proc.wait()
                raise
            return _isolated_result(status,stdout,output_bytes,strict)
