"""Private launcher executed in a new process, with no arbitrary guest Python."""
import math,os,resource,sys
def cap(kind,value):
    _,hard=resource.getrlimit(kind)
    if hard!=resource.RLIM_INFINITY:value=min(value,hard)
    resource.setrlimit(kind,(value,value))
def main():
    vm,path,timeout,steps,allocation,process,output=sys.argv[1:]
    cap(resource.RLIMIT_CORE,0)
    cap(resource.RLIMIT_CPU,max(1,math.ceil(float(timeout))))
    cap(resource.RLIMIT_AS,int(process)*1024*1024)
    cap(resource.RLIMIT_FSIZE,int(output))
    cap(resource.RLIMIT_NOFILE,32)
    os.execv(vm,[vm,"run",path,"--max-steps",steps,"--allocation-mib",allocation])
if __name__=="__main__":
    try:main()
    except Exception:sys.exit(125)
