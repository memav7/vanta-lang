"""Checked scalar LLVM AOT pilot: trusted native compilation, no guest I/O."""
from __future__ import annotations
import ctypes as C
import ctypes.util
from collections import deque
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
from .bytecode import compile_source, CompileError
ARITH={"ADD":"sadd","SUB":"ssub","MUL":"smul"}
CMP={"EQ":"eq","NE":"ne","LT":"slt","LE":"sle","GT":"sgt","GE":"sge"}
EFFECT={"PUSHI":(0,1),"PUSHB":(0,1),"LOAD":(0,1),"STORE":(1,0),
        "NEG":(1,1),"NOT":(1,1),"POP":(1,0),"DUP":(1,2),"JMP":(0,0),
        "JF":(1,0),"JT":(1,0),"RET":(1,0),**{k:(2,1) for k in (*ARITH,*CMP)}}

def _function(source,name):
    if not isinstance(source,str) or len(source.encode("utf-8"))>262144:
        raise CompileError("LLVM source limit")
    if not isinstance(name,str) or name.startswith("__v8_"):
        raise CompileError("invalid LLVM entry")
    lines=compile_source(source).splitlines()
    for i,line in enumerate(lines):
        fields=line.split()
        if fields[:2]==["FUNC",name]:
            argc,loc=int(fields[2]),int(fields[3])
            if fields[4]!="Int" or any(t!="Int" for t in fields[5:]) or argc>16 or loc>256:
                raise CompileError("LLVM pilot expects Int result and up to 16 Int arguments / 256 locals")
            return argc,loc,[x.split() for x in lines[i+1:lines.index("END",i+1)]]
    raise CompileError("LLVM entry not found")

def _flow(code):
    if not code or len(code)>4096:raise CompileError("LLVM instruction limit")
    depths={0:0};q=deque([0])
    while q:
        pc=q.popleft();op,*args=code[pc]
        if op not in EFFECT:raise CompileError("LLVM unsupported instruction: "+op)
        pop,push=EFFECT[op];h=depths[pc];n=h-pop+push
        if h<pop or n>256 or op=="RET" and h!=1:raise CompileError("LLVM stack flow")
        targets=[] if op=="RET" else [int(args[0])] if op=="JMP" else [pc+1,int(args[0])] if op in ("JF","JT") else [pc+1]
        for t in targets:
            if not 0<=t<len(code) or t in depths and depths[t]!=n:raise CompileError("LLVM branch flow")
            if t not in depths:depths[t]=n;q.append(t)
    return depths

def emit_ir(source,function):
    argc,loc,code=_function(source,function);depths=_flow(code)
    peak=max([0]+[h+EFFECT[code[pc][0]][1] for pc,h in depths.items()])
    ir=['; Checked scalar LLVM pilot',
        *(f'declare {{ i64, i1 }} @llvm.{op}.with.overflow.i64(i64, i64)' for op in ARITH.values()),
        'define i32 @vanta_scalar(i64 %fuel, ptr %out'+''.join(f', i64 %arg{i}' for i in range(argc))+') {',
        'entry:','  %remaining = alloca i64',*(f'  %l{i} = alloca i64' for i in range(loc)),
        *(f'  %s{i} = alloca i64' for i in range(peak)),
        '  %goodfuel = icmp ule i64 %fuel, 100000000','  %positive = icmp ugt i64 %fuel, 0',
        '  %nonnull = icmp ne ptr %out, null','  %valid1 = and i1 %goodfuel, %positive',
        '  %valid = and i1 %valid1, %nonnull','  br i1 %valid, label %start, label %invalid',
        'start:',f'  %entry_budget = icmp uge i64 %fuel, {argc+1}', '  br i1 %entry_budget, label %entry_ok, label %exhausted', 'entry_ok:',f'  %first = sub i64 %fuel, {argc+1}','  store i64 %first, ptr %remaining',
        *(f'  store i64 %arg{i}, ptr %l{i}' for i in range(argc)),'  br label %p0']
    for pc,h in sorted(depths.items()):
        op,*args=code[pc];tag=f'p{pc}';p=f'%v{pc}_'
        # VM charges scalar equality's two printable checks and comparison,
        # plus the scalar result conformance check on return.
        cost=4 if op in ('EQ','NE') else 2 if op=='RET' else 1
        ir += [f'{tag}:',f'  {p}fuel = load i64, ptr %remaining',
               f'  {p}has = icmp uge i64 {p}fuel, {cost}',f'  br i1 {p}has, label %{tag}_body, label %exhausted',
               f'{tag}_body:',f'  {p}left = sub i64 {p}fuel, {cost}',f'  store i64 {p}left, ptr %remaining']
        def load(slot,key):
            v=p+key;ir.append(f'  {v} = load i64, ptr %s{slot}');return v
        def store(slot,v):ir.append(f'  store i64 {v}, ptr %s{slot}')
        if op in ("PUSHI","PUSHB"):store(h,args[0])
        elif op=="LOAD":
            ir.append(f'  {p}x = load i64, ptr %l{int(args[0])}');store(h,p+'x')
        elif op=="STORE":
            v=load(h-1,'x');ir.append(f'  store i64 {v}, ptr %l{int(args[0])}')
        elif op=="DUP":store(h,load(h-1,'x'))
        elif op in ARITH or op=="NEG":
            a,b=(load(h-2,'a'),load(h-1,'b')) if op!="NEG" else ("0",load(h-1,'b'))
            intrinsic=ARITH[op] if op!="NEG" else "ssub"
            ir += [f'  {p}pair = call {{ i64, i1 }} @llvm.{intrinsic}.with.overflow.i64(i64 {a}, i64 {b})',
                   f'  {p}overflow = extractvalue {{ i64, i1 }} {p}pair, 1',
                   f'  br i1 {p}overflow, label %overflow, label %{tag}_ok',f'{tag}_ok:',
                   f'  {p}result = extractvalue {{ i64, i1 }} {p}pair, 0']
            store(h-2 if op!="NEG" else h-1,p+'result')
        elif op in CMP:
            a,b=load(h-2,'a'),load(h-1,'b')
            ir += [f'  {p}cmp = icmp {CMP[op]} i64 {a}, {b}',f'  {p}result = zext i1 {p}cmp to i64'];store(h-2,p+'result')
        elif op=="NOT":
            a=load(h-1,'a');ir += [f'  {p}cmp = icmp eq i64 {a}, 0',f'  {p}result = zext i1 {p}cmp to i64'];store(h-1,p+'result')
        elif op=="POP":pass
        elif op=="JMP":ir.append(f'  br label %p{int(args[0])}');continue
        elif op in ("JF","JT"):
            a=load(h-1,'a');ir.append(f'  {p}cond = icmp ne i64 {a}, 0')
            yes,no=(int(args[0]),pc+1) if op=="JT" else (pc+1,int(args[0]))
            ir.append(f'  br i1 {p}cond, label %p{yes}, label %p{no}');continue
        elif op=="RET":
            a=load(h-1,'a');ir += [f'  store i64 {a}, ptr %out','  ret i32 0'];continue
        ir.append(f'  br label %p{pc+1}')
    return "\n".join(ir+['overflow:','  ret i32 1','exhausted:','  ret i32 2','invalid:','  ret i32 3','}',f'define i32 @vanta_scalar_arity() {{ ret i32 {argc} }}'])+"\n"

def llvm_library(explicit=None):
    if explicit is not None:
        p=Path(explicit)
        if not p.is_absolute() or not p.is_file():raise CompileError("LLVM library must be an existing absolute path")
        return str(p)
    for n in ("LLVM-19","LLVM-17","LLVM"):
        p=C.util.find_library(n)
        if p:return p
    for p in ("/lib/x86_64-linux-gnu/libLLVM.so.19.1","/usr/lib/x86_64-linux-gnu/libLLVM.so.19.1"):
        if Path(p).is_file():return p
    raise CompileError("LLVM shared library unavailable")

def build_shared(source,function,output,*,library=None,cc=None,optimized_ir=None):
    if platform.system()!="Linux" or platform.machine() not in ("x86_64","AMD64"):
        raise CompileError("LLVM pilot supports Linux x86-64 only")
    if optimized_ir is not None and Path(optimized_ir).resolve()==Path(output).resolve():
        raise CompileError("IR and native output must have distinct paths")
    ir=emit_ir(source,function).encode();lib=C.CDLL(llvm_library(library))
    P=C.c_void_p;I=C.c_int;S=C.c_char_p;Z=C.c_size_t
    def api(n,result,args):
        f=getattr(lib,n);f.restype=result;f.argtypes=args;return f
    for n in ("LLVMInitializeX86TargetInfo","LLVMInitializeX86Target","LLVMInitializeX86TargetMC","LLVMInitializeX86AsmPrinter"):
        api(n,None,[])()
    ctx=api("LLVMContextCreate",P,[])()
    module=P();target=P();tm=opts=layout=triple=layout_string=None;msg=P()
    def dispose_message():
        if msg.value:api("LLVMDisposeMessage",None,[P])(msg);msg.value=None
    def check(code,label):
        if code:dispose_message();raise CompileError("LLVM "+label+" failed")
        dispose_message()
    output=Path(output).absolute();output.parent.mkdir(parents=True,exist_ok=True)
    try:
        buf=api("LLVMCreateMemoryBufferWithMemoryRangeCopy",P,[S,Z,S])(ir,len(ir),b"vanta")
        check(api("LLVMParseIRInContext",I,[P,P,C.POINTER(P),C.POINTER(P)])(ctx,buf,C.byref(module),C.byref(msg)),"IR parse")
        verify=api("LLVMVerifyModule",I,[P,I,C.POINTER(P)])
        check(verify(module,2,C.byref(msg)),"verification")
        triple=api("LLVMGetDefaultTargetTriple",P,[])();triple_b=C.string_at(triple)
        check(api("LLVMGetTargetFromTriple",I,[S,C.POINTER(P),C.POINTER(P)])(triple_b,C.byref(target),C.byref(msg)),"target")
        tm=api("LLVMCreateTargetMachine",P,[P,S,S,S,I,I,I])(target,triple_b,b"generic",b"",2,2,0)
        if not tm:raise CompileError("LLVM target machine unavailable")
        api("LLVMSetTarget",None,[P,S])(module,triple_b)
        layout=api("LLVMCreateTargetDataLayout",P,[P])(tm)
        layout_string=api("LLVMCopyStringRepOfTargetData",P,[P])(layout)
        api("LLVMSetDataLayout",None,[P,S])(module,C.string_at(layout_string))
        opts=api("LLVMCreatePassBuilderOptions",P,[])()
        err=api("LLVMRunPasses",P,[P,S,P,P])(module,b"default<O2>",tm,opts)
        if err:
            errmsg=api("LLVMGetErrorMessage",P,[P])(err);api("LLVMDisposeErrorMessage",None,[P])(errmsg)
            raise CompileError("LLVM optimization failed")
        check(verify(module,2,C.byref(msg)),"optimized verification")
        if optimized_ir is not None:
            rendered=api("LLVMPrintModuleToString",P,[P])(module)
            try:Path(optimized_ir).write_bytes(C.string_at(rendered))
            finally:api("LLVMDisposeMessage",None,[P])(rendered)
        with tempfile.TemporaryDirectory(prefix=".vanta-llvm-",dir=output.parent) as tmp:
            obj=Path(tmp)/"kernel.o";so=Path(tmp)/"kernel.so"
            check(api("LLVMTargetMachineEmitToFile",I,[P,P,S,I,C.POINTER(P)])(tm,module,os.fsencode(obj),1,C.byref(msg)),"object emission")
            linker=cc or shutil.which("cc")
            if not linker:raise CompileError("trusted C linker unavailable")
            proc=subprocess.run([linker,"-shared","-Wl,-z,relro,-z,now,-z,noexecstack","-o",str(so),str(obj)],capture_output=True,timeout=30)
            if proc.returncode:raise CompileError("LLVM object link failed")
            os.replace(so,output)
        return output
    finally:
        dispose_message()
        if opts:api("LLVMDisposePassBuilderOptions",None,[P])(opts)
        if layout_string:api("LLVMDisposeMessage",None,[P])(layout_string)
        if layout:api("LLVMDisposeTargetData",None,[P])(layout)
        if tm:api("LLVMDisposeTargetMachine",None,[P])(tm)
        if triple:api("LLVMDisposeMessage",None,[P])(triple)
        if module.value:api("LLVMDisposeModule",None,[P])(module)
        api("LLVMContextDispose",None,[P])(ctx)

class Kernel:
    """Host wrapper for a trusted library built by build_shared; not a sandbox."""
    def __init__(self,path,argc):
        if type(argc) is not int or not 0<=argc<=16:raise ValueError("invalid arity")
        self.argc=argc;self._lib=C.CDLL(str(Path(path).resolve()))
        arity=self._lib.vanta_scalar_arity;arity.argtypes=[];arity.restype=C.c_int32
        if arity()!=argc:raise ValueError("kernel arity mismatch")
        self._call=self._lib.vanta_scalar
        self._call.argtypes=[C.c_uint64,C.POINTER(C.c_int64)]+[C.c_int64]*argc
        self._call.restype=C.c_int32
    def invoke(self,*args,steps=1_000_000):
        if type(steps) is not int or not 1<=steps<=100_000_000 or len(args)!=self.argc or any(type(x) is not int or not -(2**63)<=x<2**63 for x in args):
            raise ValueError("invalid scalar kernel arguments or steps")
        out=C.c_int64();status=self._call(steps,C.byref(out),*args)
        if status:raise RuntimeError({1:"integer overflow",2:"execution step budget exceeded",3:"invalid kernel input"}.get(status,"kernel execution failed"))
        return out.value
