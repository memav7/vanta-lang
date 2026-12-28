"""Checked scalar LLVM AOT: typed CFG, trusted native compilation, no guest I/O."""
from __future__ import annotations
import ctypes as C
import ctypes.util
from collections import deque
from dataclasses import dataclass
import math
import os
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import tempfile
from .bytecode import compile_source, CompileError

ARITH={"ADD":"sadd","SUB":"ssub","MUL":"smul"}
CMP={"EQ":"eq","NE":"ne","LT":"slt","LE":"sle","GT":"sgt","GE":"sge"}
NUMERIC={"Int","Float"}
TYPES={"Unit":0,"Int":1,"Float":2,"Bool":3}
MAX_DEPTH=128
MAX_LIVE_STACK=4096
MAX_REACHABLE=64
MAX_TOTAL=16384
MAX_FLOW_VISITS=1_000_000
MAX_LIST_ITEMS=100_000
MAX_ARENA_CELLS=1_048_576  # 8 MiB cumulative native list storage per invocation

@dataclass
class _Function:
    name: str
    params: tuple[str,...]
    locals: int
    result: str
    code: list[list[str]]

def _functions(source,entry):
    if not isinstance(source,str) or len(source.encode("utf-8"))>262144:
        raise CompileError("LLVM source limit")
    if not isinstance(entry,str) or entry.startswith("__v8_"):
        raise CompileError("invalid LLVM entry")
    lines=compile_source(source).splitlines()
    result={}
    i=1
    while lines[i]!="DONE":
        _,name,argc,loc,ret,*params=lines[i].split()
        stop=lines.index("END",i+1)
        if int(argc)!=len(params):raise CompileError("LLVM invalid signature")
        result[name]=_Function(name,tuple(params),int(loc),ret,[x.split() for x in lines[i+1:stop]])
        i=stop+1
    if entry not in result:raise CompileError("LLVM entry not found")
    return result

def _inner_list(t):
    return t[5:-1] if isinstance(t,str) and t.startswith("List[") and t.endswith("]") else None

def _merge_collection_types(a,b):
    # An empty literal has no element values and is compatible with any
    # collection element type. All nonempty lists have a uniform static shape.
    if a==b:return a
    if a=="?":return b
    if b=="?":return a
    x,y=_inner_list(a),_inner_list(b)
    if x is None or y is None:raise CompileError("LLVM incompatible collection element types")
    return "List["+_merge_collection_types(x,y)+"]"

def _supported_type(t):
    depth=0
    while _inner_list(t) is not None:
        depth+=1;t=_inner_list(t)
    return depth<=16 and t in TYPES

def _compatible_type(actual,expected):
    if actual==expected:return True
    a,b=_inner_list(actual),_inner_list(expected)
    return a is not None and b is not None and (a=="?" or _compatible_type(a,b))

def _flow(fn,functions):
    """Type and definite-assignment fixed point on the lowered scalar CFG.

    VBC reuses lexical slots; at a join, a slot is available only when all
    predecessor states agree on its initialized type. Stack types must match.
    These trusted compiler-generated instructions, not arbitrary VBC input,
    are the source of the native lowering.
    """
    code=fn.code
    if len(fn.params)>16 or not len(fn.params)<=fn.locals<=256 or any(not _supported_type(t) for t in (*fn.params,fn.result)):
        raise CompileError("LLVM expects supported signatures with up to 16 arguments / 256 locals")
    if not code or len(code)>4096:raise CompileError("LLVM instruction limit")
    states={0:((),fn.params+(None,)*(fn.locals-len(fn.params)),())}
    q=deque([0]);calls=set();peak=0;visits=0
    def need(condition,msg):
        if not condition:raise CompileError("LLVM "+msg)
    while q:
        visits+=1
        need(visits<=MAX_FLOW_VISITS,"dataflow work limit")
        pc=q.popleft();op,*args=code[pc];stack,local,handlers=states[pc]
        vals=list(stack);slots=list(local)
        def pop():
            need(vals,"stack underflow")
            return vals.pop()
        if op in ("PUSHI","PUSHB","PUSHF","PUSHU"):
            vals.append({"PUSHI":"Int","PUSHB":"Bool","PUSHF":"Float","PUSHU":"Unit"}[op])
        elif op in ("LOAD","STORE"):
            j=int(args[0]);need(0<=j<len(slots),"local slot limit")
            if op=="LOAD":
                need(slots[j] is not None,"uninitialized or inconsistent local")
                vals.append(slots[j])
            else:slots[j]=pop()
        elif op=="LIST":
            n=int(args[0]);need(0<=n<=128 and n<=len(vals),"list literal length")
            elem="?"
            for _ in range(n):elem=_merge_collection_types(elem,pop())
            vals.append("List["+elem+"]")
        elif op=="LISTFLAT":
            n=int(args[0]);need(1<=n<=256 and n<=len(vals),"flat-list chunk count")
            elem="?"
            for _ in range(n):
                inner=_inner_list(pop());need(inner is not None,"flat-list requires chunks")
                elem=_merge_collection_types(elem,inner)
            vals.append("List["+elem+"]")
        elif op=="LEN":
            need(_inner_list(pop()) is not None,"len requires a native list")
            vals.append("Int")
        elif op=="INDEX":
            need(pop()=="Int","index requires Int")
            inner=_inner_list(pop())
            need(inner is not None and inner!="?","index requires a typed native list")
            vals.append(inner)
        elif op=="DUP":
            t=pop();vals.extend((t,t))
        elif op=="POP":pop()
        elif op=="NEG":
            t=pop();need(t in NUMERIC,"numeric negation");vals.append(t)
        elif op=="NOT":
            need(pop()=="Bool","Boolean negation");vals.append("Bool")
        elif op in (*ARITH,"MOD","DIV"):
            b,a=pop(),pop();need(a in NUMERIC and b in NUMERIC,"numeric operands")
            need(op!="MOD" or a==b=="Int","integer modulo operands")
            vals.append("Float" if op=="DIV" or "Float" in (a,b) else "Int")
        elif op in CMP:
            b,a=pop(),pop()
            need((a in NUMERIC and b in NUMERIC) or op in ("EQ","NE") and a==b and a in TYPES,"comparison types")
            vals.append("Bool")
        elif op in ("JF","JT"):need(pop()=="Bool","Boolean branch")
        elif op=="JMP":pass
        elif op=="TRY":
            need(not vals and len(handlers)<32,"invalid exception handler stack")
            handler=int(args[0]);need(0<=handler<len(code),"invalid handler target")
            handlers=handlers+(handler,)
        elif op=="ENDTRY":
            need(not vals and handlers,"invalid ENDTRY")
            handlers=handlers[:-1]
        elif op=="THROW":
            need(pop()=="Int","exception code must be Int")
        elif op=="CALL":
            target=args[0];n=int(args[1])
            need(target in functions,"unsupported native call: "+target)
            callee=functions[target];need(n==len(callee.params) and n<=len(vals),"call arity")
            actual=tuple(vals[len(vals)-n:]);need(all(_compatible_type(a,b) for a,b in zip(actual,callee.params)),"call argument types")
            if n:del vals[-n:]
            vals.append(callee.result);calls.add(target)
        elif op=="RET":
            need(not handlers and len(vals)==1 and _compatible_type(pop(),fn.result),"return type or live exception handler")
        else:raise CompileError("LLVM unsupported instruction: "+op)
        peak=max(peak,len(stack),len(vals))
        need(peak<=256,"stack item limit")
        successors=() if op in ("RET","THROW") else (int(args[0]),) if op=="JMP" else (pc+1,int(args[0])) if op in ("JF","JT") else (pc+1,)
        edges=[(target,(tuple(vals),tuple(slots),handlers)) for target in successors]
        if op in ("THROW","CALL") and handlers:
            # Only explicit guest throws unwind. Fatal traps use a distinct
            # status and bypass all catch/finally blocks.
            edges.append((handlers[-1],(("Int",),tuple(slots),handlers[:-1])))
            peak=max(peak,1)
        for t,new in edges:
            need(0<=t<len(code),"branch target")
            if t in states:
                old=states[t];need(old[0]==new[0],"stack type join")
                need(old[2]==new[2],"handler stack join")
                new=(old[0],tuple(a if a==b else None for a,b in zip(old[1],new[1])),old[2])
                if new==old:continue
            states[t]=new;q.append(t)
    return states,peak,sorted(calls)

# Exact integer ratio, matching runtime/numeric.hpp: no prior double rounding
# of the operands. Divisor is known nonzero, shifts are well within 128 bits.
_RATIO_IR="""define internal double @vanta_ratio(i64 %a, i64 %b) {
entry:
  %an = icmp slt i64 %a, 0
  %bn = icmp slt i64 %b, 0
  %neg = xor i1 %an, %bn
  %sign = select i1 %neg, i64 -9223372036854775808, i64 0
  %iszero = icmp eq i64 %a, 0
  br i1 %iszero, label %zero, label %nonzero
zero:
  %z = bitcast i64 %sign to double
  ret double %z
nonzero:
  %am = sub i64 0, %a
  %bm = sub i64 0, %b
  %x = select i1 %an, i64 %am, i64 %a
  %y = select i1 %bn, i64 %bm, i64 %b
  %xc = call i64 @llvm.ctlz.i64(i64 %x, i1 false)
  %yc = call i64 @llvm.ctlz.i64(i64 %y, i1 false)
  %e0 = sub i64 %yc, %xc
  %epos = icmp sge i64 %e0, 0
  %ne0 = sub i64 0, %e0
  %xa = select i1 %epos, i64 0, i64 %ne0
  %ya = select i1 %epos, i64 %e0, i64 0
  %xs = zext i64 %xa to i128
  %ys = zext i64 %ya to i128
  %xx = zext i64 %x to i128
  %yy = zext i64 %y to i128
  %shiftx = shl i128 %xx, %xs
  %shifty = shl i128 %yy, %ys
  %less = icmp ult i128 %shiftx, %shifty
  %dec = zext i1 %less to i64
  %exp = sub i64 %e0, %dec
  %shift = sub i64 52, %exp
  %shpos = icmp sge i64 %shift, 0
  %nshift = sub i64 0, %shift
  %na = select i1 %shpos, i64 %shift, i64 0
  %da = select i1 %shpos, i64 0, i64 %nshift
  %ns = zext i64 %na to i128
  %ds = zext i64 %da to i128
  %n = shl i128 %xx, %ns
  %d = shl i128 %yy, %ds
  %q = udiv i128 %n, %d
  %r = urem i128 %n, %d
  %rest = sub i128 %d, %r
  %above = icmp ugt i128 %r, %rest
  %tie = icmp eq i128 %r, %rest
  %odd = trunc i128 %q to i1
  %tieodd = and i1 %tie, %odd
  %roundup = or i1 %above, %tieodd
  %inc = zext i1 %roundup to i128
  %rounded = add i128 %q, %inc
  %narrow = trunc i128 %rounded to i64
  %mantissa = uitofp i64 %narrow to double
  %eb = add i64 %exp, 971
  %ebits = shl i64 %eb, 52
  %scale = bitcast i64 %ebits to double
  %value = fmul double %mantissa, %scale
  %vbits = bitcast double %value to i64
  %signed = or i64 %vbits, %sign
  %res = bitcast i64 %signed to double
  ret double %res
}"""

# Exact mixed numeric comparison. Saturating conversion is defined at and
# beyond the int64 limits (unlike a bare fptosi); separate range checks retain
# the correct ordering even when conversion saturates.
_MIXCMP_IR="""define internal i32 @vanta_mixcmp(i64 %a, double %b) {
entry:
  %lo = fcmp olt double %b, -9.2233720368547758e+18
  %hi = fcmp oge double %b, 9.2233720368547758e+18
  %t = call i64 @llvm.fptosi.sat.i64.f64(double %b)
  %il = icmp slt i64 %a, %t
  %ig = icmp sgt i64 %a, %t
  %ie = icmp eq i64 %a, %t
  %exact = sitofp i64 %t to double
  %fl = fcmp olt double %exact, %b
  %fg = fcmp ogt double %exact, %b
  %eil = and i1 %ie, %fl
  %eig = and i1 %ie, %fg
  %l = or i1 %il, %eil
  %g = or i1 %ig, %eig
  %gval = select i1 %g, i32 1, i32 0
  %lval = select i1 %l, i32 -1, i32 %gval
  %high = select i1 %hi, i32 -1, i32 %lval
  %ret = select i1 %lo, i32 1, i32 %high
  ret i32 %ret
}"""

def _bits(value):
    return struct.unpack("<q",struct.pack("<d",value))[0]

def _float(bits):
    return struct.unpack("<d",struct.pack("<q",bits))[0]

def _emit_argument_charges(params):
    ir=[]
    for i,t in enumerate(params):
        if _inner_list(t) is None:continue
        p=f'%arg{i}_'
        ir += [f'  {p}list = inttoptr i64 %arg{i} to ptr',
               f'  {p}costptr = getelementptr i64, ptr {p}list, i64 1',
               f'  {p}fullcost = load i64, ptr {p}costptr',
               f'  {p}cost = sub i64 {p}fullcost, 1',
               f'  {p}fuel = load i64, ptr %remaining',
               f'  {p}has = icmp uge i64 {p}fuel, {p}cost',
               f'  br i1 {p}has, label %arg{i}_ok, label %exhausted',
               f'arg{i}_ok:',
               f'  {p}left = sub i64 {p}fuel, {p}cost',
               f'  store i64 {p}left, ptr %remaining']
    return ir

def _emit_function(fn,states,peak,ids,inline,uses_arena):
    argc=len(fn.params)
    arena_params=', ptr %arena, ptr %used' if uses_arena else ''
    ir=[f'define internal i32 @vanta_guest{ids[fn.name]}(ptr %remaining, i32 %depth, i32 %stackbase, ptr %out'+arena_params+''.join(f', i64 %arg{i}' for i in range(argc))+')'+(' alwaysinline' if inline else '')+' {',
        'entry:',*(f'  %l{i} = alloca i64' for i in range(fn.locals)),
        *(f'  %s{i} = alloca i64' for i in range(peak)),
        '  %callout = alloca i64',
        '  %fuel = load i64, ptr %remaining',f'  %entry_budget = icmp uge i64 %fuel, {argc+1}',
        '  br i1 %entry_budget, label %entry_ok, label %exhausted','entry_ok:',
        f'  %first = sub i64 %fuel, {argc+1}','  store i64 %first, ptr %remaining',
        *([] if not any(_inner_list(t) is not None for t in fn.params) else _emit_argument_charges(fn.params)),
        f'  %depthok = icmp ult i32 %depth, {MAX_DEPTH}',
        '  br i1 %depthok, label %depth_ok, label %depth_limit','depth_ok:',
        *(f'  store i64 %arg{i}, ptr %l{i}' for i in range(argc)),'  br label %p0']
    for pc,(stack,_,handlers) in sorted(states.items()):
        h=len(stack);op,*args=fn.code[pc];tag=f'p{pc}';p=f'%v{pc}_'
        cost=4 if op in ('EQ','NE') else 2 if op=='RET' else 1
        ir += [f'{tag}:',f'  {p}fuel = load i64, ptr %remaining',
               f'  {p}has = icmp uge i64 {p}fuel, {cost}',f'  br i1 {p}has, label %{tag}_body, label %exhausted',
               f'{tag}_body:',f'  {p}left = sub i64 {p}fuel, {cost}',f'  store i64 {p}left, ptr %remaining']
        def check_push():
            # The VM limit counts live operand cells in suspended callers,
            # but not callee arguments after those are transferred.
            ir.extend((f'  {p}stackok = icmp ult i32 %stackbase, {MAX_LIVE_STACK-h}',
                       f'  br i1 {p}stackok, label %{tag}_push, label %stack_limit',
                       f'{tag}_push:'))
        if op in ("PUSHI","PUSHB","PUSHF","PUSHU","LOAD","DUP") or (op=="LIST" and int(args[0])==0):check_push()
        def load(slot,key):
            v=p+key;ir.append(f'  {v} = load i64, ptr %s{slot}');return v
        def store(slot,v):ir.append(f'  store i64 {v}, ptr %s{slot}')
        def as_float(v,typ,key):
            ans=p+key;instr='bitcast' if typ=="Float" else 'sitofp'
            ir.append(f'  {ans} = {instr} i64 {v} to double')
            return ans
        def finite(v):
            # Float cells hold the exact binary64 bits, including signed zero.
            bits=p+'bits';ir.extend((f'  {bits} = bitcast double {v} to i64',
                   f'  {p}exp = and i64 {bits}, 9218868437227405312',
                   f'  {p}finite = icmp ne i64 {p}exp, 9218868437227405312',
                   f'  br i1 {p}finite, label %{tag}_finite, label %nonfinite',
                   f'{tag}_finite:'))
            return bits
        if op in ("PUSHI","PUSHB"):store(h,args[0])
        elif op=="PUSHF":store(h,_bits(float(args[0])))
        elif op=="PUSHU":store(h,0)
        elif op=="LOAD":
            ir.append(f'  {p}x = load i64, ptr %l{int(args[0])}');store(h,p+'x')
        elif op=="STORE":
            v=load(h-1,'x');ir.append(f'  store i64 {v}, ptr %l{int(args[0])}')
        elif op=="LIST":
            n=int(args[0])
            values=[load(h-n+i,f'item{i}') for i in range(n)]
            ir += [f'  {p}offset = load i64, ptr %used',
                   f'  {p}ok = icmp ule i64 {p}offset, {MAX_ARENA_CELLS-n-2}',
                   f'  br i1 {p}ok, label %{tag}_alloc, label %memory_limit',
                   f'{tag}_alloc:',
                   f'  {p}next = add i64 {p}offset, {n+2}',
                   f'  store i64 {p}next, ptr %used',
                   f'  {p}list = getelementptr i64, ptr %arena, i64 {p}offset',
                   f'  store i64 {n}, ptr {p}list']
            # Cached logical conformance work is exact up to the maximum
            # supported fuel, then saturates. This bounds traversal of DAGs
            # containing repeated immutable child references to O(1) per call.
            cost=str(n+1)
            if n and _inner_list(stack[h-n]) is not None:
                cost="1"
                for i,value in enumerate(values):
                    ir += [f'  {p}child{i} = inttoptr i64 {value} to ptr',
                           f'  {p}cptr{i} = getelementptr i64, ptr {p}child{i}, i64 1',
                           f'  {p}ccost{i} = load i64, ptr {p}cptr{i}',
                           f'  {p}csum{i} = add i64 {cost}, {p}ccost{i}']
                    cost=p+f'csum{i}'
                ir += [f'  {p}overcap = icmp ugt i64 {cost}, 100000001',
                       f'  {p}capped = select i1 {p}overcap, i64 100000001, i64 {cost}']
                cost=p+'capped'
            ir += [f'  {p}costptr = getelementptr i64, ptr {p}list, i64 1',
                   f'  store i64 {cost}, ptr {p}costptr']
            for i,value in enumerate(values):
                ir += [f'  {p}elt{i} = getelementptr i64, ptr {p}list, i64 {i+2}',
                       f'  store i64 {value}, ptr {p}elt{i}']
            ir.append(f'  {p}handle = ptrtoint ptr {p}list to i64')
            store(h-n,p+'handle')
        elif op=="LISTFLAT":
            n=int(args[0])
            size="0";cost="1";chunks=[]
            for i in range(n):
                raw=load(h-n+i,f'item{i}')
                q=p+f'chunk{i}_'
                ir += [f'  {q}ptr = inttoptr i64 {raw} to ptr',
                       f'  {q}len = load i64, ptr {q}ptr',
                       f'  {q}costptr = getelementptr i64, ptr {q}ptr, i64 1',
                       f'  {q}cost = load i64, ptr {q}costptr',
                       f'  {q}elemcost = sub i64 {q}cost, 1',
                       f'  {q}total = add i64 {size}, {q}len',
                       f'  {q}sumcost = add i64 {cost}, {q}elemcost']
                chunks.append((q,size))
                size=q+'total';cost=q+'sumcost'
            ir += [f'  {p}sizeok = icmp ule i64 {size}, {MAX_LIST_ITEMS}',
                   f'  br i1 {p}sizeok, label %{tag}_sizeok, label %list_limit',
                   f'{tag}_sizeok:',
                   f'  {p}extra = add i64 {size}, {n}',
                   f'  {p}morefuel = load i64, ptr %remaining',
                   f'  {p}fuelok = icmp uge i64 {p}morefuel, {p}extra',
                   f'  br i1 {p}fuelok, label %{tag}_fuelok, label %exhausted',
                   f'{tag}_fuelok:',
                   f'  {p}moreleft = sub i64 {p}morefuel, {p}extra',
                   f'  store i64 {p}moreleft, ptr %remaining',
                   f'  {p}cells = add i64 {size}, 2',
                   f'  {p}offset = load i64, ptr %used',
                   f'  {p}next = add i64 {p}offset, {p}cells',
                   f'  {p}ok = icmp ule i64 {p}next, {MAX_ARENA_CELLS}',
                   f'  br i1 {p}ok, label %{tag}_alloc, label %memory_limit',
                   f'{tag}_alloc:',
                   f'  store i64 {p}next, ptr %used',
                   f'  {p}list = getelementptr i64, ptr %arena, i64 {p}offset',
                   f'  store i64 {size}, ptr {p}list',
                   f'  {p}costptr = getelementptr i64, ptr {p}list, i64 1',
                   f'  {p}cap = icmp ugt i64 {cost}, 100000001',
                   f'  {p}capped = select i1 {p}cap, i64 100000001, i64 {cost}',
                   f'  store i64 {p}capped, ptr {p}costptr',
                   f'  {p}data = getelementptr i64, ptr {p}list, i64 2']
            for q,start in chunks:
                ir += [f'  {q}dest = getelementptr i64, ptr {p}data, i64 {start}',
                       f'  {q}src = getelementptr i64, ptr {q}ptr, i64 2',
                       f'  {q}bytes = mul i64 {q}len, 8',
                       f'  call void @llvm.memcpy.p0.p0.i64(ptr {q}dest, ptr {q}src, i64 {q}bytes, i1 false)']
            ir.append(f'  {p}handle = ptrtoint ptr {p}list to i64')
            store(h-n,p+'handle')
        elif op=="LEN":
            a=load(h-1,'a')
            ir += [f'  {p}list = inttoptr i64 {a} to ptr',
                   f'  {p}length = load i64, ptr {p}list']
            store(h-1,p+'length')
        elif op=="INDEX":
            a,b=load(h-2,'a'),load(h-1,'b')
            # Unsigned comparison rejects negative indices as well.
            ir += [f'  {p}list = inttoptr i64 {a} to ptr',
                   f'  {p}length = load i64, ptr {p}list',
                   f'  {p}ok = icmp ult i64 {b}, {p}length',
                   f'  br i1 {p}ok, label %{tag}_index, label %index_error',
                   f'{tag}_index:',
                   f'  {p}offset = add i64 {b}, 2',
                   f'  {p}elt = getelementptr i64, ptr {p}list, i64 {p}offset',
                   f'  {p}value = load i64, ptr {p}elt']
            store(h-2,p+'value')
        elif op=="DUP":store(h,load(h-1,'x'))
        elif op=="NEG" and stack[-1]=="Float":
            b=load(h-1,'b')
            ir.append(f'  {p}result = xor i64 {b}, -9223372036854775808')
            store(h-1,p+'result')
        elif op in ARITH or op=="NEG":
            a,b=(load(h-2,'a'),load(h-1,'b')) if op!="NEG" else ("0",load(h-1,'b'))
            if op!="NEG" and "Float" in stack[-2:]:
                x=as_float(a,stack[-2],'fa');y=as_float(b,stack[-1],'fb')
                fop={"ADD":"fadd","SUB":"fsub","MUL":"fmul"}[op]
                ir.append(f'  {p}value = {fop} double {x}, {y}')
                store(h-2,finite(p+'value'))
            else:
                intrinsic=ARITH[op] if op!="NEG" else "ssub"
                ir += [f'  {p}pair = call {{ i64, i1 }} @llvm.{intrinsic}.with.overflow.i64(i64 {a}, i64 {b})',
                       f'  {p}overflow = extractvalue {{ i64, i1 }} {p}pair, 1',
                       f'  br i1 {p}overflow, label %overflow, label %{tag}_ok',f'{tag}_ok:',
                       f'  {p}result = extractvalue {{ i64, i1 }} {p}pair, 0']
                store(h-2 if op!="NEG" else h-1,p+'result')
        elif op=="MOD":
            a,b=load(h-2,'a'),load(h-1,'b')
            ir += [f'  {p}nonzero = icmp ne i64 {b}, 0',f'  br i1 {p}nonzero, label %{tag}_mod, label %zero',
                   f'{tag}_mod:',f'  {p}min = icmp eq i64 {a}, -9223372036854775808',
                   f'  {p}minus = icmp eq i64 {b}, -1',f'  {p}special = and i1 {p}min, {p}minus',
                   f'  {p}divisor = select i1 {p}special, i64 1, i64 {b}',
                   f'  {p}rem = srem i64 {a}, {p}divisor',f'  {p}rneg = icmp slt i64 {p}rem, 0',
                   f'  {p}bneg = icmp slt i64 {b}, 0',f'  {p}diff = xor i1 {p}rneg, {p}bneg',
                   f'  {p}rnonzero = icmp ne i64 {p}rem, 0',f'  {p}adjust = and i1 {p}diff, {p}rnonzero',
                   f'  {p}adj = add i64 {p}rem, {b}',f'  {p}result = select i1 {p}adjust, i64 {p}adj, i64 {p}rem']
            store(h-2,p+'result')
        elif op=="DIV":
            a,b=load(h-2,'a'),load(h-1,'b')
            if stack[-2:]==("Int","Int"):
                ir += [f'  {p}nonzero = icmp ne i64 {b}, 0',f'  br i1 {p}nonzero, label %{tag}_div, label %zero',
                       f'{tag}_div:',f'  {p}value = call double @vanta_ratio(i64 {a}, i64 {b})']
            else:
                x=as_float(a,stack[-2],'fa');y=as_float(b,stack[-1],'fb')
                ir += [f'  {p}nonzero = fcmp one double {y}, 0.0',f'  br i1 {p}nonzero, label %{tag}_div, label %zero',
                       f'{tag}_div:',f'  {p}value = fdiv double {x}, {y}']
            store(h-2,finite(p+'value'))
        elif op in CMP:
            a,b=load(h-2,'a'),load(h-1,'b')
            x,y=stack[-2:]
            if x==y=="Float":
                fa=as_float(a,x,'fa');fb=as_float(b,y,'fb')
                fcmp={"EQ":"oeq","NE":"one","LT":"olt","LE":"ole","GT":"ogt","GE":"oge"}[op]
                ir.append(f'  {p}cmp = fcmp {fcmp} double {fa}, {fb}')
            elif "Float" in (x,y):
                if x=="Int":
                    fl=as_float(b,y,'fb');integer=a;cmp=CMP[op]
                else:
                    fl=as_float(a,x,'fa');integer=b;cmp={"LT":"sgt","LE":"sge","GT":"slt","GE":"sle","EQ":"eq","NE":"ne"}[op]
                ir += [f'  {p}order = call i32 @vanta_mixcmp(i64 {integer}, double {fl})',
                       f'  {p}cmp = icmp {cmp} i32 {p}order, 0']
            else:ir.append(f'  {p}cmp = icmp {CMP[op]} i64 {a}, {b}')
            ir.append(f'  {p}result = zext i1 {p}cmp to i64');store(h-2,p+'result')
        elif op=="NOT":
            a=load(h-1,'a');ir += [f'  {p}cmp = icmp eq i64 {a}, 0',f'  {p}result = zext i1 {p}cmp to i64'];store(h-1,p+'result')
        elif op in ("POP","TRY","ENDTRY"):pass
        elif op=="THROW":
            a=load(h-1,'code')
            if handlers:
                ir += [f'  {p}catch_stackok = icmp ult i32 %stackbase, {MAX_LIVE_STACK}',
                       f'  br i1 {p}catch_stackok, label %{tag}_catch, label %stack_limit',
                       f'{tag}_catch:']
                store(0,a)
                ir.append(f'  br label %p{handlers[-1]}')
            else:ir += [f'  store i64 {a}, ptr %out','  ret i32 8']
            continue
        elif op=="CALL":
            n=int(args[1]);values=[load(h-n+i,f'a{i}') for i in range(n)]
            ir += [f'  {p}depth = add i32 %depth, 1',
                   f'  {p}base = add i32 %stackbase, {h-n}',
                   f'  {p}status = call i32 @vanta_guest{ids[args[0]]}(ptr %remaining, i32 {p}depth, i32 {p}base, ptr %callout'+arena_params+''.join(f', i64 {a}' for a in values)+')',
                   f'  {p}success = icmp eq i32 {p}status, 0',f'  br i1 {p}success, label %{tag}_call_ok, label %{tag}_call_error',
                   f'{tag}_call_error:',f'  {p}thrown = icmp eq i32 {p}status, 8',
                   f'  br i1 {p}thrown, label %{tag}_call_throw, label %{tag}_fatal',
                   f'{tag}_fatal:',f'  ret i32 {p}status',
                   f'{tag}_call_throw:',f'  {p}exception = load i64, ptr %callout']
            if handlers:
                ir += [f'  {p}catch_stackok = icmp ult i32 %stackbase, {MAX_LIVE_STACK}',
                       f'  br i1 {p}catch_stackok, label %{tag}_catch, label %stack_limit',
                       f'{tag}_catch:']
                store(0,p+'exception')
                ir.append(f'  br label %p{handlers[-1]}')
            else:ir += [f'  store i64 {p}exception, ptr %out','  ret i32 8']
            ir += [f'{tag}_call_ok:',f'  {p}result = load i64, ptr %callout']
            if n==0:check_push()
            store(h-n,p+'result')
        elif op=="JMP":ir.append(f'  br label %p{int(args[0])}');continue
        elif op in ("JF","JT"):
            a=load(h-1,'a');ir.append(f'  {p}cond = icmp ne i64 {a}, 0')
            yes,no=(int(args[0]),pc+1) if op=="JT" else (pc+1,int(args[0]))
            ir.append(f'  br i1 {p}cond, label %p{yes}, label %p{no}');continue
        elif op=="RET":
            a=load(h-1,'a')
            if _inner_list(fn.result) is not None:
                ir += [f'  {p}list = inttoptr i64 {a} to ptr',
                       f'  {p}costptr = getelementptr i64, ptr {p}list, i64 1',
                       f'  {p}fullcost = load i64, ptr {p}costptr',
                       f'  {p}cost = sub i64 {p}fullcost, 1',
                       f'  {p}retfuel = load i64, ptr %remaining',
                       f'  {p}retok = icmp uge i64 {p}retfuel, {p}cost',
                       f'  br i1 {p}retok, label %{tag}_ret, label %exhausted',
                       f'{tag}_ret:',
                       f'  {p}retleft = sub i64 {p}retfuel, {p}cost',
                       f'  store i64 {p}retleft, ptr %remaining']
            ir += [f'  store i64 {a}, ptr %out','  ret i32 0'];continue
        ir.append(f'  br label %p{pc+1}')
    return ir+['overflow:','  ret i32 1','exhausted:','  ret i32 2','zero:','  ret i32 4','nonfinite:','  ret i32 5','depth_limit:','  ret i32 6','stack_limit:','  ret i32 7','memory_limit:','  ret i32 9','index_error:','  ret i32 10','list_limit:','  ret i32 11','}']

def emit_ir(source,function):
    functions=_functions(source,function);q=deque([function]);analysis={};total=0
    while q:
        name=q.popleft()
        if name in analysis:continue
        fn=functions[name]
        total+=len(fn.code)
        if len(analysis)>=MAX_REACHABLE or total>MAX_TOTAL:raise CompileError("LLVM reachable graph limit")
        analysis[name]=_flow(fn,functions)
        q.extend(c for c in analysis[name][2] if c not in analysis)
    ids={name:i for i,name in enumerate(analysis)}
    entry=functions[function];argc=len(entry.params)
    if any(t not in TYPES for t in (*entry.params,entry.result)):
        raise CompileError("LLVM host ABI requires scalar entry signature")
    uses_arena=any(functions[n].code[pc][0] in ('LIST','LISTFLAT') for n,(states,_,_) in analysis.items() for pc in states)
    ir=['; Checked scalar LLVM native lowering',
        *(f'declare {{ i64, i1 }} @llvm.{op}.with.overflow.i64(i64, i64)' for op in ARITH.values()),
        'declare i64 @llvm.ctlz.i64(i64, i1 immarg)',
        'declare i64 @llvm.fptosi.sat.i64.f64(double)',_RATIO_IR,_MIXCMP_IR]
    if uses_arena:ir += ['declare ptr @malloc(i64)', 'declare void @free(ptr)', 'declare void @llvm.memcpy.p0.p0.i64(ptr, ptr, i64, i1 immarg)']
    for name,(states,peak,calls) in analysis.items():
        ir.extend(_emit_function(functions[name],states,peak,ids,len(analysis)==1 and not calls,uses_arena))
    # Preserve the existing machine ABI: i64 cells. Float cells are raw
    # binary64 bits; Bool cells are 0/1; Unit is 0. Metadata is exported for
    # the host wrapper. Validate raw foreign input before invoking the guest.
    ir += ['define i32 @vanta_scalar(i64 %fuel, ptr %out'+''.join(f', i64 %arg{i}' for i in range(argc))+') {',
           'entry:','  %remaining = alloca i64','  %goodfuel = icmp ule i64 %fuel, 100000000',
           '  %positive = icmp ugt i64 %fuel, 0','  %nonnull = icmp ne ptr %out, null',
           '  %valid1 = and i1 %goodfuel, %positive','  %valid2 = and i1 %valid1, %nonnull']
    valid='%valid2'
    for i,t in enumerate(entry.params):
        if t=="Int":continue
        if t=="Float":
            ir += [f'  %argexp{i} = and i64 %arg{i}, 9218868437227405312',
                   f'  %argok{i} = icmp ne i64 %argexp{i}, 9218868437227405312']
        elif t=="Bool":ir.append(f'  %argok{i} = icmp ule i64 %arg{i}, 1')
        else:ir.append(f'  %argok{i} = icmp eq i64 %arg{i}, 0')
        ir.append(f'  %argvalid{i} = and i1 {valid}, %argok{i}');valid=f'%argvalid{i}'
    ir += [f'  br i1 {valid}, label %start, label %invalid','start:',
           '  store i64 %fuel, ptr %remaining']
    if uses_arena:
        ir += ['  %used = alloca i64',
               f'  %arena = call ptr @malloc(i64 {MAX_ARENA_CELLS*8})',
               '  %arenaok = icmp ne ptr %arena, null',
               '  br i1 %arenaok, label %arena_ok, label %arena_error',
               'arena_error:', '  ret i32 9','arena_ok:',
               '  store i64 0, ptr %used']
    ir += ['  %status = call i32 @vanta_guest0(ptr %remaining, i32 0, i32 0, ptr %out'+
           (', ptr %arena, ptr %used' if uses_arena else '')+''.join(f', i64 %arg{i}' for i in range(argc))+')']
    if uses_arena:ir.append('  call void @free(ptr %arena)')
    ir += ['  ret i32 %status','invalid:','  ret i32 3','}',
           f'define i32 @vanta_scalar_arity() {{ ret i32 {argc} }}',
           f'define i32 @vanta_scalar_result_type() {{ ret i32 {TYPES[entry.result]} }}',
           'define i32 @vanta_scalar_param_type(i32 %index) {','entry:',
           '  switch i32 %index, label %invalid [']
    ir += [f'    i32 {i}, label %p{i}' for i in range(argc)]
    ir += ['  ]']
    for i,t in enumerate(entry.params):ir += [f'p{i}:',f'  ret i32 {TYPES[t]}']
    ir += ['invalid:','  ret i32 -1','}']
    return "\n".join(ir)+"\n"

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
            proc=subprocess.run([linker,"-shared","-Wl,-z,relro,-z,now,-z,noexecstack,-z,defs","-o",str(so),str(obj)],capture_output=True,timeout=30)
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
    """Host wrapper for a trusted library built by build_shared; not a sandbox.

    Existing all-Int pilot libraries without scalar type metadata remain
    usable. New libraries export their exact scalar signature.
    """
    def __init__(self,path,argc):
        if type(argc) is not int or not 0<=argc<=16:raise ValueError("invalid arity")
        self.argc=argc;self._lib=C.CDLL(str(Path(path).resolve()))
        arity=self._lib.vanta_scalar_arity;arity.argtypes=[];arity.restype=C.c_int32
        if arity()!=argc:raise ValueError("kernel arity mismatch")
        param_metadata=hasattr(self._lib,"vanta_scalar_param_type")
        result_metadata=hasattr(self._lib,"vanta_scalar_result_type")
        if param_metadata!=result_metadata:raise ValueError("incomplete kernel signature")
        if param_metadata:
            type_at=self._lib.vanta_scalar_param_type;type_at.argtypes=[C.c_int32];type_at.restype=C.c_int32
            result_type=self._lib.vanta_scalar_result_type;result_type.argtypes=[];result_type.restype=C.c_int32
            ids={v:k for k,v in TYPES.items()}
            try:self.parameter_types=tuple(ids[type_at(i)] for i in range(argc));self.result_type=ids[result_type()]
            except KeyError:raise ValueError("unsupported kernel signature") from None
        else:
            self.parameter_types=("Int",)*argc;self.result_type="Int"
        self._call=self._lib.vanta_scalar
        self._call.argtypes=[C.c_uint64,C.POINTER(C.c_int64)]+[C.c_int64]*argc
        self._call.restype=C.c_int32

    @staticmethod
    def _encode(value,typ):
        if typ=="Int" and type(value) is int and -(2**63)<=value<2**63:return value
        if typ=="Bool" and type(value) is bool:return int(value)
        if typ=="Float" and type(value) is float and math.isfinite(value):return _bits(value)
        if typ=="Unit" and value is None:return 0
        raise ValueError("invalid scalar kernel argument")

    def invoke(self,*args,steps=1_000_000):
        if type(steps) is not int or not 1<=steps<=100_000_000 or len(args)!=self.argc:
            raise ValueError("invalid scalar kernel arguments or steps")
        encoded=[self._encode(v,t) for v,t in zip(args,self.parameter_types)]
        out=C.c_int64();status=self._call(steps,C.byref(out),*encoded)
        if status:
            raise RuntimeError({1:"integer overflow",2:"execution step budget exceeded",
                                3:"invalid kernel input",4:"division by zero",5:"non-finite floating-point result",
                                6:"call depth limit exceeded",7:"operand stack limit exceeded",8:"uncaught guest exception",9:"native list allocation budget exceeded",10:"list index out of bounds",11:"collection length limit exceeded"}.get(status,"kernel execution failed"))
        if self.result_type=="Float":return _float(out.value)
        if self.result_type=="Bool":return bool(out.value)
        if self.result_type=="Unit":return None
        return out.value
