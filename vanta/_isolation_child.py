"""Private launcher executed in a new process, with no arbitrary guest Python."""
import math,os,resource,sys
def cap(kind,value):
    _,hard=resource.getrlimit(kind)
    if hard!=resource.RLIM_INFINITY:value=min(value,hard)
    resource.setrlimit(kind,(value,value))
def main():
    vm,path,timeout,steps,allocation,process,output,mode=sys.argv[1:]
    if mode not in ("strict","trusted"):raise ValueError("invalid policy")
    if mode=="strict":
        # Drop privilege escalation before exec'ing the trusted runtime.
        if not sys.platform.startswith("linux"):raise RuntimeError("Linux required")
        import ctypes
        libc=ctypes.CDLL(None,use_errno=True)
        libc.prctl.argtypes=[ctypes.c_int]+[ctypes.c_ulong]*4
        if libc.prctl(38,1,0,0,0)!=0:raise RuntimeError("no_new_privs unavailable")
    cap(resource.RLIMIT_CORE,0)
    cap(resource.RLIMIT_CPU,max(1,math.ceil(float(timeout))))
    # Darwin's dyld/shared-cache virtual mappings make Linux-sized RLIMIT_AS
    # unusable at exec time. The explicitly trusted non-Linux fallback has
    # no OS memory ceiling; its guest allocation accounting still applies.
    if sys.platform.startswith("linux"):
        cap(resource.RLIMIT_AS,int(process)*1024*1024)
    cap(resource.RLIMIT_FSIZE,int(output))
    cap(resource.RLIMIT_NOFILE,32)
    args=[vm,"run",path,"--max-steps",steps,"--allocation-mib",allocation]
    if mode=="strict":args.extend(["--sandbox","strict"])
    os.execv(vm,args)
if __name__=="__main__":
    try:main()
    except Exception:sys.exit(125)
