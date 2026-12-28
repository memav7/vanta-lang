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
MAX_ARENA_CELLS=1_048_576  # 8 MiB cumulative native immutable storage per invocation
RECORD_TYPE="RecordValue"
RECORD_TAGS={"Int":1,"Bool":2,"Float":3,"Record":4,"String":5}
RECORD_NATIVE={"__v8_recEmpty":((),RECORD_TYPE), "__v8_collectionFail":(("Int",),"List[Int]")}
for _field in RECORD_TAGS:
    _actual=RECORD_TYPE if _field=="Record" else _field
    RECORD_NATIVE["__v8_recPush"+_field]=((RECORD_TYPE,_actual),RECORD_TYPE)
    RECORD_NATIVE["__v8_recGet"+_field]=((RECORD_TYPE,"Int"),_actual)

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

def _supported_type(t, *, boundary=False):
    depth=0
    while _inner_list(t) is not None:
        depth+=1;t=_inner_list(t)
    return depth<=16 and (t in TYPES or (not boundary and t in (RECORD_TYPE,"String")))

def _printable_type(t):
    while _inner_list(t) is not None:t=_inner_list(t)
    return t in TYPES or t=="String"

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
        if op in ("PUSHI","PUSHB","PUSHF","PUSHU","PUSHS"):
            vals.append({"PUSHI":"Int","PUSHB":"Bool","PUSHF":"Float","PUSHU":"Unit","PUSHS":"String"}[op])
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
            t=pop();need(t=="String" or _inner_list(t) is not None,"len requires a native list or string")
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
            b,a=pop(),pop()
            if op=="ADD" and a==b=="String":vals.append("String")
            else:
                need(a in NUMERIC and b in NUMERIC,"numeric operands")
                need(op!="MOD" or a==b=="Int","integer modulo operands")
                vals.append("Float" if op=="DIV" or "Float" in (a,b) else "Int")
        elif op in CMP:
            b,a=pop(),pop()
            if op in ("EQ","NE") and _inner_list(a) is not None and _inner_list(b) is not None:
                merged=_merge_collection_types(a,b)
                need(_printable_type(_concrete_empty(merged)),"non-printable collection comparison")
            else:need((a in NUMERIC and b in NUMERIC) or a==b=="String" or op in ("EQ","NE") and a==b and a in TYPES,"comparison types")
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
            need(target in functions or target in RECORD_NATIVE,"unsupported native call: "+target)
            if target in functions:
                callee=functions[target];params,result=callee.params,callee.result
                calls.add(target)
            else:params,result=RECORD_NATIVE[target]
            need(n==len(params) and n<=len(vals),"call arity")
            actual=tuple(vals[len(vals)-n:]);need(all(_compatible_type(a,b) for a,b in zip(actual,params)),"call argument types")
            if n:del vals[-n:]
            vals.append(result)
        elif op=="RET":
            need(not handlers and len(vals)==1 and _compatible_type(pop(),fn.result),"return type or live exception handler")
        else:raise CompileError("LLVM unsupported instruction: "+op)
        peak=max(peak,len(stack),len(vals))
        need(peak<=256,"stack item limit")
        successors=() if op in ("RET","THROW") else (int(args[0]),) if op=="JMP" else (pc+1,int(args[0])) if op in ("JF","JT") else (pc+1,)
        edges=[(target,(tuple(vals),tuple(slots),handlers)) for target in successors]
        if handlers and (op=="THROW" or (op=="CALL" and args[0] in functions)):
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

def _emit_function(fn,states,peak,ids,inline,uses_arena,literals):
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
        list_eq=op in ('EQ','NE') and _inner_list(stack[-1]) is not None
        cost=4 if op in ('EQ','NE') and not list_eq else 2 if op=='RET' else 1
        ir += [f'{tag}:',f'  {p}fuel = load i64, ptr %remaining',
               f'  {p}has = icmp uge i64 {p}fuel, {cost}',f'  br i1 {p}has, label %{tag}_body, label %exhausted',
               f'{tag}_body:',f'  {p}left = sub i64 {p}fuel, {cost}',f'  store i64 {p}left, ptr %remaining']
        def check_push():
            # The VM limit counts live operand cells in suspended callers,
            # but not callee arguments after those are transferred.
            ir.extend((f'  {p}stackok = icmp ult i32 %stackbase, {MAX_LIVE_STACK-h}',
                       f'  br i1 {p}stackok, label %{tag}_push, label %stack_limit',
                       f'{tag}_push:'))
        if op in ("PUSHI","PUSHB","PUSHF","PUSHU","PUSHS","LOAD","DUP") or (op=="LIST" and int(args[0])==0):check_push()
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
        elif op=="PUSHS":
            symbol=literals[args[0]]
            ir += [f'  {p}status = call i32 @vanta_string_concat(ptr %arena, ptr %used, i64 ptrtoint (ptr @{symbol} to i64), i64 ptrtoint (ptr @vanta_empty_string to i64), ptr %callout)',
                   f'  {p}ok = icmp eq i32 {p}status, 0',f'  br i1 {p}ok, label %{tag}_string_ok, label %{tag}_string_error',
                   f'{tag}_string_error:',f'  ret i32 {p}status',f'{tag}_string_ok:',f'  {p}result = load i64, ptr %callout']
            store(h,p+'result')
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
            if stack[-1]=="String":
                ir += [f'  {p}morefuel = load i64, ptr %remaining',
                       f'  {p}cost = lshr i64 {p}length, 6',
                       f'  {p}fuelok = icmp uge i64 {p}morefuel, {p}cost',
                       f'  br i1 {p}fuelok, label %{tag}_len, label %exhausted',
                       f'{tag}_len:',f'  {p}moreleft = sub i64 {p}morefuel, {p}cost',
                       f'  store i64 {p}moreleft, ptr %remaining',
                       f'  {p}cpptr = getelementptr i64, ptr {p}list, i64 1',
                       f'  {p}cp = load i64, ptr {p}cpptr']
                store(h-1,p+'cp')
            else:store(h-1,p+'length')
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
        elif op=="ADD" and stack[-2:]==("String","String"):
            a,b=load(h-2,'a'),load(h-1,'b')
            ir += [f'  {p}status = call i32 @vanta_string_concat(ptr %arena, ptr %used, i64 {a}, i64 {b}, ptr %callout)',
                   f'  {p}ok = icmp eq i32 {p}status, 0',f'  br i1 {p}ok, label %{tag}_string_ok, label %{tag}_string_error',
                   f'{tag}_string_error:',f'  ret i32 {p}status',f'{tag}_string_ok:',f'  {p}result = load i64, ptr %callout']
            store(h-2,p+'result')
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
            if list_eq:
                typ=_concrete_empty(_merge_collection_types(x,y))
                # The VM first charges printable() for both complete trees.
                # A cached conformance count has the same bound and shape.
                ir += [f'  {p}leftlist = inttoptr i64 {a} to ptr',
                       f'  {p}rightlist = inttoptr i64 {b} to ptr',
                       f'  {p}leftcostptr = getelementptr i64, ptr {p}leftlist, i64 1',
                       f'  {p}rightcostptr = getelementptr i64, ptr {p}rightlist, i64 1',
                       f'  {p}leftcost = load i64, ptr {p}leftcostptr',
                       f'  {p}rightcost = load i64, ptr {p}rightcostptr',
                       f'  {p}totalcost = add i64 {p}leftcost, {p}rightcost',
                       f'  {p}eqfuel = load i64, ptr %remaining',
                       f'  {p}eqok = icmp uge i64 {p}eqfuel, {p}totalcost',
                       f'  br i1 {p}eqok, label %{tag}_eq, label %exhausted',
                       f'{tag}_eq:',
                       f'  {p}eqleft = sub i64 {p}eqfuel, {p}totalcost',
                       f'  store i64 {p}eqleft, ptr %remaining',
                       f'  {p}eqstatus = call i32 @vanta_equal_{_equal_key(typ)}(ptr %remaining, i64 {a}, i64 {b})',
                       f'  {p}eqtrap = icmp eq i32 {p}eqstatus, 2',
                       f'  br i1 {p}eqtrap, label %exhausted, label %{tag}_eqdone',
                       f'{tag}_eqdone:',
                       f'  {p}cmp = icmp eq i32 {p}eqstatus, {1 if op=="EQ" else 0}']
            elif x==y=="String":
                ir += [f'  {p}status = call i32 @vanta_string_cmp(ptr %remaining, i64 {a}, i64 {b}, ptr %callout)',
                       f'  {p}ok = icmp eq i32 {p}status, 0',
                       f'  br i1 {p}ok, label %{tag}_string_cmp, label %exhausted',
                       f'{tag}_string_cmp:',f'  {p}order = load i32, ptr %callout',
                       f'  {p}cmp = icmp {CMP[op]} i32 {p}order, 0']
            elif x==y=="Float":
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
        elif op=="CALL" and args[0] in RECORD_NATIVE:
            n=int(args[1]);values=[load(h-n+i,f'a{i}') for i in range(n)]
            name=args[0]
            # Native calls charge one dispatch tick and one per scalar/opaque
            # argument, independently of the outer VBC CALL tick.
            ir += [f'  {p}nativefuel = load i64, ptr %remaining',
                   f'  {p}nativeok = icmp uge i64 {p}nativefuel, {n+1}',
                   f'  br i1 {p}nativeok, label %{tag}_native, label %exhausted',
                   f'{tag}_native:', f'  {p}nativeleft = sub i64 {p}nativefuel, {n+1}',
                   f'  store i64 {p}nativeleft, ptr %remaining']
            if name=="__v8_collectionFail":
                ir += [f'  {p}validcode = icmp ule i64 {values[0]}, 8',
                       f'  {p}status64 = add i64 {values[0]}, 20',
                       f'  {p}status32 = trunc i64 {p}status64 to i32',
                       f'  {p}status = select i1 {p}validcode, i32 {p}status32, i32 20',
                       f'  ret i32 {p}status']
                continue
            if name=="__v8_recEmpty":
                check_push()
                store(h,'ptrtoint (ptr @vanta_empty_record to i64)')
            else:
                push=name.startswith("__v8_recPush")
                field=name[len("__v8_recPush"):] if push else name[len("__v8_recGet"):]
                fieldtag=RECORD_TAGS[field]
                callargs=(f'ptr %remaining, ptr %arena, ptr %used, i64 {values[0]}, i64 {values[1]}, i64 {fieldtag}, ptr %callout'
                          if push else f'i64 {values[0]}, i64 {values[1]}, i64 {fieldtag}, ptr %callout')
                ir += [f'  {p}status = call i32 @vanta_record_{"push" if push else "get"}({callargs})',
                       f'  {p}success = icmp eq i32 {p}status, 0',
                       f'  br i1 {p}success, label %{tag}_native_ok, label %{tag}_native_trap',
                       f'{tag}_native_trap:',f'  ret i32 {p}status',
                       f'{tag}_native_ok:',f'  {p}result = load i64, ptr %callout']
                store(h-n,p+'result')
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

# Record nodes are immutable [length, depth, (tag,value)...] allocations in
# the same invocation arena as lists. A record is never a foreign ABI value:
# only trusted lowered instructions can construct a handle. Every projection
# checks its field tag because nominal source types erase to RecordValue.
_RECORD_IR="""@vanta_empty_record = private constant [2 x i64] [i64 0, i64 1], align 8

define internal i32 @vanta_record_push(ptr %remaining, ptr %arena, ptr %used, i64 %raw, i64 %value, i64 %tag, ptr %out) {
entry:
  %record = inttoptr i64 %raw to ptr
  %n = load i64, ptr %record
  %hasroom = icmp ult i64 %n, 32
  br i1 %hasroom, label %fuel, label %bounds
fuel:
  %nextn = add i64 %n, 1
  %fuelold = load i64, ptr %remaining
  %fuelok = icmp uge i64 %fuelold, %nextn
  br i1 %fuelok, label %depth, label %exhausted
depth:
  %fuelleft = sub i64 %fuelold, %nextn
  store i64 %fuelleft, ptr %remaining
  %dptr = getelementptr i64, ptr %record, i64 1
  %olddepth = load i64, ptr %dptr
  %nested = icmp eq i64 %tag, 4
  br i1 %nested, label %child, label %depthcheck
child:
  %childptr = inttoptr i64 %value to ptr
  %childdptr = getelementptr i64, ptr %childptr, i64 1
  %childdepth = load i64, ptr %childdptr
  %candidate = add i64 %childdepth, 1
  br label %depthcheck
depthcheck:
  %needdepth = phi i64 [1, %depth], [%candidate, %child]
  %deeper = icmp ugt i64 %needdepth, %olddepth
  %newdepth = select i1 %deeper, i64 %needdepth, i64 %olddepth
  %depthok = icmp ule i64 %newdepth, 16
  br i1 %depthok, label %alloc, label %bounds
alloc:
  %oldfields = mul i64 %n, 2
  %cells = add i64 %oldfields, 4
  %offset = load i64, ptr %used
  %next = add i64 %offset, %cells
  %ok = icmp ule i64 %next, 1048576
  br i1 %ok, label %copy, label %memory
copy:
  store i64 %next, ptr %used
  %destination = getelementptr i64, ptr %arena, i64 %offset
  store i64 %nextn, ptr %destination
  %newdptr = getelementptr i64, ptr %destination, i64 1
  store i64 %newdepth, ptr %newdptr
  %olddata = getelementptr i64, ptr %record, i64 2
  %newdata = getelementptr i64, ptr %destination, i64 2
  %copybytes = mul i64 %oldfields, 8
  call void @llvm.memcpy.p0.p0.i64(ptr %newdata, ptr %olddata, i64 %copybytes, i1 false)
  %tagptr = getelementptr i64, ptr %newdata, i64 %oldfields
  store i64 %tag, ptr %tagptr
  %valueptr = getelementptr i64, ptr %tagptr, i64 1
  store i64 %value, ptr %valueptr
  %result = ptrtoint ptr %destination to i64
  store i64 %result, ptr %out
  ret i32 0
bounds:
  ret i32 13
exhausted:
  ret i32 2
memory:
  ret i32 9
}

define internal i32 @vanta_record_get(i64 %raw, i64 %index, i64 %tag, ptr %out) {
entry:
  %record = inttoptr i64 %raw to ptr
  %n = load i64, ptr %record
  %ok = icmp ult i64 %index, %n
  br i1 %ok, label %field, label %bounds
field:
  %fieldoffset = mul i64 %index, 2
  %offset = add i64 %fieldoffset, 2
  %tagptr = getelementptr i64, ptr %record, i64 %offset
  %actualtag = load i64, ptr %tagptr
  %typeok = icmp eq i64 %tag, %actualtag
  br i1 %typeok, label %get, label %mismatch
get:
  %valueptr = getelementptr i64, ptr %tagptr, i64 1
  %value = load i64, ptr %valueptr
  store i64 %value, ptr %out
  ret i32 0
bounds:
  ret i32 14
mismatch:
  ret i32 15
}"""

# Strings are trusted UTF-8 bytes with cached Unicode-scalar count. Literal
# globals are compiler-validated; every evaluated string uses arena storage.
# Concatenation of complete UTF-8 sequences preserves validity and code count.
_STRING_IR="""@vanta_empty_string = private constant [2 x i64] [i64 0, i64 0], align 8

declare i32 @memcmp(ptr, ptr, i64)

define internal i32 @vanta_string_concat(ptr %arena, ptr %used, i64 %a, i64 %b, ptr %out) {
entry:
  %x = inttoptr i64 %a to ptr
  %y = inttoptr i64 %b to ptr
  %xn = load i64, ptr %x
  %yn = load i64, ptr %y
  %n = add i64 %xn, %yn
  %limit = icmp ule i64 %n, 1000000
  br i1 %limit, label %alloc, label %string_limit
alloc:
  %rounded = add i64 %n, 7
  %payloadcells = lshr i64 %rounded, 3
  %cells = add i64 %payloadcells, 2
  %offset = load i64, ptr %used
  %next = add i64 %offset, %cells
  %ok = icmp ule i64 %next, 1048576
  br i1 %ok, label %copy, label %memory
copy:
  store i64 %next, ptr %used
  %dest = getelementptr i64, ptr %arena, i64 %offset
  store i64 %n, ptr %dest
  %xcpaddr = getelementptr i64, ptr %x, i64 1
  %ycpaddr = getelementptr i64, ptr %y, i64 1
  %xcp = load i64, ptr %xcpaddr
  %ycp = load i64, ptr %ycpaddr
  %cp = add i64 %xcp, %ycp
  %cpaddr = getelementptr i64, ptr %dest, i64 1
  store i64 %cp, ptr %cpaddr
  %xbyte = getelementptr i64, ptr %x, i64 2
  %ybyte = getelementptr i64, ptr %y, i64 2
  %destbyte = getelementptr i64, ptr %dest, i64 2
  %desttail = getelementptr i8, ptr %destbyte, i64 %xn
  call void @llvm.memcpy.p0.p0.i64(ptr %destbyte, ptr %xbyte, i64 %xn, i1 false)
  call void @llvm.memcpy.p0.p0.i64(ptr %desttail, ptr %ybyte, i64 %yn, i1 false)
  %result = ptrtoint ptr %dest to i64
  store i64 %result, ptr %out
  ret i32 0
string_limit:
  ret i32 16
memory:
  ret i32 9
}

define internal i32 @vanta_string_cmp(ptr %remaining, i64 %a, i64 %b, ptr %out) {
entry:
  %x = inttoptr i64 %a to ptr
  %y = inttoptr i64 %b to ptr
  %xn = load i64, ptr %x
  %yn = load i64, ptr %y
  %shorter = icmp ult i64 %xn, %yn
  %n = select i1 %shorter, i64 %xn, i64 %yn
  %cost = lshr i64 %n, 6
  %fuel = load i64, ptr %remaining
  %ok = icmp uge i64 %fuel, %cost
  br i1 %ok, label %compare, label %exhausted
compare:
  %left = sub i64 %fuel, %cost
  store i64 %left, ptr %remaining
  %xbyte = getelementptr i64, ptr %x, i64 2
  %ybyte = getelementptr i64, ptr %y, i64 2
  %memcmp = call i32 @memcmp(ptr %xbyte, ptr %ybyte, i64 %n)
  %same = icmp eq i32 %memcmp, 0
  %longer = icmp ugt i64 %xn, %yn
  %notshort = select i1 %longer, i32 1, i32 0
  %lenorder = select i1 %shorter, i32 -1, i32 %notshort
  %order = select i1 %same, i32 %lenorder, i32 %memcmp
  store i32 %order, ptr %out
  ret i32 0
exhausted:
  ret i32 2
}"""

def _string_literal(symbol,hexbytes):
    try:
        data=bytes.fromhex(hexbytes) if hexbytes!="-" else b""
        text=data.decode("utf-8",errors="strict")
    except ValueError as exc:raise CompileError("LLVM invalid UTF-8 string literal") from exc
    if len(data)>1_000_000:raise CompileError("LLVM string byte limit exceeded")
    encoded=''.join('\\'+f'{b:02X}' for b in data)
    return f'@{symbol} = private constant {{ i64, i64, [{len(data)} x i8] }} {{ i64 {len(data)}, i64 {len(text)}, [{len(data)} x i8] c"{encoded}" }}, align 8'

# Collection entry ABI uses bounded, pointer-free i64 cells. A scalar consumes
# one cell; a list consumes a length cell followed by recursively encoded
# elements. Only trusted native pointers to the input/output buffers cross the
# machine ABI. All lengths, scalar encodings and exact input consumption are
# validated natively before any guest function is called.
MAX_ABI_CELLS=MAX_ARENA_CELLS

def _type_id(t):
    depth=0
    while _inner_list(t) is not None:
        t=_inner_list(t);depth+=1
    return TYPES[t]+4*depth

def _id_type(n):
    if not 0<=n<4*17:raise ValueError("unsupported kernel signature")
    depth,base=divmod(n,4)
    return 'List['*depth+tuple(TYPES)[base]+']'*depth

def _scalar_valid(t,v,tag):
    if t=="Int":return [],"true"
    if t=="Float":
        return [f'  %{tag}_exp = and i64 {v}, 9218868437227405312',
                f'  %{tag}_valid = icmp ne i64 %{tag}_exp, 9218868437227405312'],f'%{tag}_valid'
    if t=="Bool":return [f'  %{tag}_valid = icmp ule i64 {v}, 1'],f'%{tag}_valid'
    return [f'  %{tag}_valid = icmp eq i64 {v}, 0'],f'%{tag}_valid'

_WIRE_IR="""define internal i32 @vanta_wire_read(ptr %buffer, i64 %size, ptr %pos, ptr %out) {
entry:
  %index = load i64, ptr %pos
  %ok = icmp ult i64 %index, %size
  br i1 %ok, label %read, label %bad
read:
  %addr = getelementptr i64, ptr %buffer, i64 %index
  %value = load i64, ptr %addr
  store i64 %value, ptr %out
  %next = add i64 %index, 1
  store i64 %next, ptr %pos
  ret i32 0
bad:
  ret i32 3
}
define internal i32 @vanta_wire_write(ptr %buffer, i64 %size, ptr %pos, i64 %value) {
entry:
  %index = load i64, ptr %pos
  %ok = icmp ult i64 %index, %size
  br i1 %ok, label %write, label %bad
write:
  %addr = getelementptr i64, ptr %buffer, i64 %index
  store i64 %value, ptr %addr
  %next = add i64 %index, 1
  store i64 %next, ptr %pos
  ret i32 0
bad:
  ret i32 12
}"""

def _concrete_empty(t):
    # A '?' element type arises only where there are no actual elements.
    # Choosing any primitive leaf for such empty shapes is unobservable.
    inner=_inner_list(t)
    if inner is not None:return "List["+_concrete_empty(inner)+"]"
    return "Int" if t=="?" else t

def _equal_key(t):
    depth=0;leaf=t
    while _inner_list(leaf) is not None:leaf=_inner_list(leaf);depth+=1
    return "string_"+str(depth) if leaf=="String" else str(_type_id(t))

def _emit_equal(t):
    key=_equal_key(t);inner=_inner_list(t)
    ir=[f'define internal i32 @vanta_equal_{key}(ptr %remaining, i64 %a, i64 %b) {{',
        'entry:','  %fuel = load i64, ptr %remaining','  %has = icmp ugt i64 %fuel, 0',
        '  br i1 %has, label %check, label %exhausted','check:',
        '  %left = sub i64 %fuel, 1','  store i64 %left, ptr %remaining']
    if inner is None:
        if t=="String":
            ir+=['  %out = alloca i32',
                 '  %status = call i32 @vanta_string_cmp(ptr %remaining, i64 %a, i64 %b, ptr %out)',
                 '  %ok = icmp eq i32 %status, 0',
                 '  br i1 %ok, label %string_eq, label %exhausted',
                 'string_eq:', '  %order = load i32, ptr %out','  %eq = icmp eq i32 %order, 0']
        elif t=="Float":ir+=['  %x = bitcast i64 %a to double','  %y = bitcast i64 %b to double',
                           '  %eq = fcmp oeq double %x, %y']
        else:ir+=['  %eq = icmp eq i64 %a, %b']
        return ir+['  %result = zext i1 %eq to i32','  ret i32 %result','exhausted:','  ret i32 2','}']
    return ir+['  %x = inttoptr i64 %a to ptr','  %y = inttoptr i64 %b to ptr',
               '  %nx = load i64, ptr %x','  %ny = load i64, ptr %y','  %same = icmp eq i64 %nx, %ny',
               '  br i1 %same, label %init, label %different','init:',
               '  %datax = getelementptr i64, ptr %x, i64 2','  %datay = getelementptr i64, ptr %y, i64 2',
               '  br label %loop','loop:','  %i = phi i64 [0, %init], [%next, %advance]',
               '  %more = icmp ult i64 %i, %nx','  br i1 %more, label %item, label %equal','item:',
               '  %px = getelementptr i64, ptr %datax, i64 %i','  %py = getelementptr i64, ptr %datay, i64 %i',
               '  %ex = load i64, ptr %px','  %ey = load i64, ptr %py',
               f'  %status = call i32 @vanta_equal_{_equal_key(inner)}(ptr %remaining, i64 %ex, i64 %ey)',
               '  %match = icmp eq i32 %status, 1','  br i1 %match, label %advance, label %stop',
               'advance:','  %next = add i64 %i, 1','  br label %loop','stop:','  ret i32 %status',
               'different:','  ret i32 0','equal:','  ret i32 1','exhausted:','  ret i32 2','}']

def _wire_decode(t):
    key=_type_id(t);inner=_inner_list(t)
    ir=[f'define internal i32 @vanta_decode_{key}(ptr %input, i64 %size, ptr %pos, ptr %arena, ptr %used, ptr %out) {{','entry:']
    if inner is None:
        ir+=['  %status = call i32 @vanta_wire_read(ptr %input, i64 %size, ptr %pos, ptr %out)',
             '  %ok = icmp eq i32 %status, 0',
             '  br i1 %ok, label %check, label %bad','check:',
             '  %value = load i64, ptr %out']
        valid_ir,valid=_scalar_valid(t,'%value','leaf')
        return ir+valid_ir+[f'  br i1 {valid}, label %good, label %bad','good:','  ret i32 0','bad:','  ret i32 3','}']
    ir+=['  %lentmp = alloca i64',
         '  %status = call i32 @vanta_wire_read(ptr %input, i64 %size, ptr %pos, ptr %lentmp)',
         '  %ok = icmp eq i32 %status, 0','  br i1 %ok, label %length, label %bad','length:',
         '  %len = load i64, ptr %lentmp',f'  %bounded = icmp ule i64 %len, {MAX_LIST_ITEMS}',
         # Each element needs >=1 cell, even an empty nested list. Avoid large
         # reservations for a truncated wire buffer.
         '  %readpos = load i64, ptr %pos','  %remaining = sub i64 %size, %readpos',
         '  %fits = icmp ule i64 %len, %remaining','  %valid = and i1 %bounded, %fits',
         '  br i1 %valid, label %allocate, label %bad','allocate:',
         '  %offset = load i64, ptr %used','  %cells = add i64 %len, 2','  %next = add i64 %offset, %cells',
         f'  %capacity = icmp ule i64 %next, {MAX_ARENA_CELLS}',
         '  br i1 %capacity, label %init, label %memory','init:',
         '  store i64 %next, ptr %used',
         '  %list = getelementptr i64, ptr %arena, i64 %offset','  store i64 %len, ptr %list',
         '  %data = getelementptr i64, ptr %list, i64 2','  br label %loop','loop:',
         '  %i = phi i64 [0, %init], [%advance, %nextitem]',
         '  %cost = phi i64 [1, %init], [%sum, %nextitem]',
         '  %more = icmp ult i64 %i, %len','  br i1 %more, label %item, label %finish','item:',
         '  %element = getelementptr i64, ptr %data, i64 %i',
         f'  %child = call i32 @vanta_decode_{_type_id(inner)}(ptr %input, i64 %size, ptr %pos, ptr %arena, ptr %used, ptr %element)',
         '  %childok = icmp eq i32 %child, 0','  br i1 %childok, label %nextitem, label %failed','nextitem:']
    extra='1'
    if _inner_list(inner) is not None:
        ir+=['  %handle = load i64, ptr %element','  %childlist = inttoptr i64 %handle to ptr',
             '  %costaddr = getelementptr i64, ptr %childlist, i64 1',
             '  %subcost = load i64, ptr %costaddr']
        extra='%subcost'
    return ir+[f'  %sum = add i64 %cost, {extra}','  %advance = add i64 %i, 1','  br label %loop','finish:',
               '  %costptr = getelementptr i64, ptr %list, i64 1',
               '  %overflow = icmp ugt i64 %cost, 100000001',
               '  %capped = select i1 %overflow, i64 100000001, i64 %cost',
               '  store i64 %capped, ptr %costptr',
               '  %result = ptrtoint ptr %list to i64','  store i64 %result, ptr %out','  ret i32 0',
               'bad:','  ret i32 3','memory:','  ret i32 9','failed:','  ret i32 %child','}']

def _wire_encode(t):
    key=_type_id(t);inner=_inner_list(t)
    ir=[f'define internal i32 @vanta_encode_{key}(ptr %output, i64 %size, ptr %pos, i64 %value) {{','entry:']
    if inner is None:
        return ir+['  %status = call i32 @vanta_wire_write(ptr %output, i64 %size, ptr %pos, i64 %value)',
                   '  ret i32 %status','}']
    return ir+['  %list = inttoptr i64 %value to ptr','  %len = load i64, ptr %list',
               '  %status = call i32 @vanta_wire_write(ptr %output, i64 %size, ptr %pos, i64 %len)',
               '  %ok = icmp eq i32 %status, 0','  br i1 %ok, label %init, label %bad','init:',
               '  %data = getelementptr i64, ptr %list, i64 2','  br label %loop','loop:',
               '  %i = phi i64 [0, %init], [%next, %advance]',
               '  %more = icmp ult i64 %i, %len','  br i1 %more, label %item, label %finish','item:',
               '  %element = getelementptr i64, ptr %data, i64 %i','  %child = load i64, ptr %element',
               f'  %result = call i32 @vanta_encode_{_type_id(inner)}(ptr %output, i64 %size, ptr %pos, i64 %child)',
               '  %wrote = icmp eq i32 %result, 0','  br i1 %wrote, label %advance, label %bad','advance:',
               '  %next = add i64 %i, 1','  br label %loop','finish:','  ret i32 0','bad:','  ret i32 12','}']

def _collection_wrapper(entry):
    argc=len(entry.params)
    def shapes(types):
        found=set()
        for t in types:
            while t is not None:
                found.add(t);t=_inner_list(t)
        return sorted(found,key=_type_id)
    ir=[_WIRE_IR]
    for t in shapes(entry.params):ir.extend(_wire_decode(t))
    for t in shapes([entry.result]):ir.extend(_wire_encode(t))
    ir += ['define i32 @vanta_collection(i64 %fuel, ptr %input, i64 %incells, ptr %output, i64 %outcapacity, ptr %outcells) {',
           'entry:',
           '  %remaining = alloca i64','  %used = alloca i64','  %inpos = alloca i64',
           '  %outpos = alloca i64','  %result = alloca i64','  %status = alloca i32',
           *(f'  %arg{i} = alloca i64' for i in range(argc)),
           '  %goodfuel = icmp ule i64 %fuel, 100000000','  %positive = icmp ugt i64 %fuel, 0',
           f'  %goodin = icmp ule i64 %incells, {MAX_ABI_CELLS}',f'  %goodout = icmp ule i64 %outcapacity, {MAX_ABI_CELLS}',
           '  %inptr = icmp ne ptr %input, null','  %noinput = icmp eq i64 %incells, 0',
           '  %inputok = or i1 %inptr, %noinput','  %outputok = icmp ne ptr %output, null',
           '  %countok = icmp ne ptr %outcells, null',
           '  %ok1 = and i1 %goodfuel, %positive','  %ok2 = and i1 %goodin, %goodout',
           '  %ok3 = and i1 %inputok, %outputok','  %ok4 = and i1 %ok1, %ok2',
           '  %ok5 = and i1 %ok3, %countok','  %ok = and i1 %ok4, %ok5',
           '  br i1 %ok, label %allocate, label %invalid','allocate:',
           '  store i64 0, ptr %outcells',
           f'  %arena = call ptr @malloc(i64 {MAX_ARENA_CELLS*8})','  %allocated = icmp ne ptr %arena, null',
           '  br i1 %allocated, label %decode, label %memory','decode:',
           '  store i64 0, ptr %inpos','  store i64 0, ptr %used','  store i64 %fuel, ptr %remaining']
    for i,t in enumerate(entry.params):
        ir += [f'  %decode{i} = call i32 @vanta_decode_{_type_id(t)}(ptr %input, i64 %incells, ptr %inpos, ptr %arena, ptr %used, ptr %arg{i})',
               f'  store i32 %decode{i}, ptr %status',f'  %decoded{i} = icmp eq i32 %decode{i}, 0',
               f'  br i1 %decoded{i}, label %d{i}, label %cleanup',f'd{i}:']
    ir += ['  %consumed = load i64, ptr %inpos','  %exact = icmp eq i64 %consumed, %incells',
           '  store i32 3, ptr %status','  br i1 %exact, label %run, label %cleanup','run:',
           *(f'  %value{i} = load i64, ptr %arg{i}' for i in range(argc)),
           '  %guest = call i32 @vanta_guest0(ptr %remaining, i32 0, i32 0, ptr %result, ptr %arena, ptr %used'+
           ''.join(f', i64 %value{i}' for i in range(argc))+')',
           '  store i32 %guest, ptr %status','  %success = icmp eq i32 %guest, 0',
           '  br i1 %success, label %encode, label %cleanup','encode:',
           '  store i64 0, ptr %outpos','  %retvalue = load i64, ptr %result',
           f'  %encoded = call i32 @vanta_encode_{_type_id(entry.result)}(ptr %output, i64 %outcapacity, ptr %outpos, i64 %retvalue)',
           '  store i32 %encoded, ptr %status','  %wrote = icmp eq i32 %encoded, 0',
           '  br i1 %wrote, label %commit, label %cleanup','commit:',
           '  %written = load i64, ptr %outpos','  store i64 %written, ptr %outcells',
           '  br label %cleanup','cleanup:','  call void @free(ptr %arena)',
           '  %code = load i32, ptr %status','  ret i32 %code',
           'invalid:','  ret i32 3','memory:','  ret i32 9','}']
    return ir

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
    if any(not _supported_type(t,boundary=True) for t in (*entry.params,entry.result)):
        raise CompileError("LLVM unsupported external signature; record and closure values remain invocation-local")
    collection_abi=any(_inner_list(t) is not None for t in (*entry.params,entry.result))
    reachable=[functions[n].code[pc] for n,(states,_,_) in analysis.items() for pc in states]
    uses_records=any(op[0]=='CALL' and op[1] in RECORD_NATIVE for op in reachable)
    literals={key:f"vanta_literal_{i}" for i,key in enumerate(sorted({op[1] for op in reachable if op[0]=="PUSHS"}))}
    uses_strings=bool(literals) or any("String" in t for n,(states,_,_) in analysis.items()
        for st,loc,_ in states.values() for t in (*st,*loc) if t is not None)
    uses_arena=collection_abi or uses_records or uses_strings or any(op[0] in ('LIST','LISTFLAT') for op in reachable)
    ir=['; Checked scalar LLVM native lowering',
        *(f'declare {{ i64, i1 }} @llvm.{op}.with.overflow.i64(i64, i64)' for op in ARITH.values()),
        'declare i64 @llvm.ctlz.i64(i64, i1 immarg)',
        'declare i64 @llvm.fptosi.sat.i64.f64(double)',_RATIO_IR,_MIXCMP_IR]
    if uses_arena:ir += ['declare ptr @malloc(i64)', 'declare void @free(ptr)', 'declare void @llvm.memcpy.p0.p0.i64(ptr, ptr, i64, i1 immarg)']
    if uses_records:ir.append(_RECORD_IR)
    if uses_strings:ir.extend([_STRING_IR,*(_string_literal(symbol,key) for key,symbol in literals.items())])
    equal_types=set()
    for name,(states,_,_) in analysis.items():
        for pc,(stack,_,_) in states.items():
            if functions[name].code[pc][0] in ("EQ","NE") and _inner_list(stack[-1]) is not None:
                t=_concrete_empty(_merge_collection_types(*stack[-2:]))
                while t is not None:equal_types.add(t);t=_inner_list(t)
    for t in sorted(equal_types,key=_equal_key):ir.extend(_emit_equal(t))
    for name,(states,peak,calls) in analysis.items():
        ir.extend(_emit_function(functions[name],states,peak,ids,len(analysis)==1 and not calls,uses_arena,literals))
    # Preserve the existing machine ABI: i64 cells. Float cells are raw
    # binary64 bits; Bool cells are 0/1; Unit is 0. Metadata is exported for
    # the host wrapper. Validate raw foreign input before invoking the guest.
    if collection_abi:
        ir.extend(_collection_wrapper(entry))
    else:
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
        ir += ['  ret i32 %status','invalid:','  ret i32 3','}']
    ir += [           f'define i32 @vanta_scalar_arity() {{ ret i32 {argc} }}',
           f'define i32 @vanta_scalar_result_type() {{ ret i32 {_type_id(entry.result)} }}',
           'define i32 @vanta_scalar_param_type(i32 %index) {','entry:',
           '  switch i32 %index, label %invalid [']
    ir += [f'    i32 {i}, label %p{i}' for i in range(argc)]
    ir += ['  ]']
    for i,t in enumerate(entry.params):ir += [f'p{i}:',f'  ret i32 {_type_id(t)}']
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
            self.parameter_types=tuple(_id_type(type_at(i)) for i in range(argc))
            self.result_type=_id_type(result_type())
        else:
            self.parameter_types=("Int",)*argc;self.result_type="Int"
        self.collection_abi=any(_inner_list(t) is not None for t in (*self.parameter_types,self.result_type))
        if self.collection_abi:
            self._call=self._lib.vanta_collection
            self._call.argtypes=[C.c_uint64,C.POINTER(C.c_int64),C.c_uint64,
                                 C.POINTER(C.c_int64),C.c_uint64,C.POINTER(C.c_uint64)]
        else:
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

    @staticmethod
    def _decode(value,typ):
        if typ=="Float":return _float(value)
        if typ=="Bool":return bool(value)
        if typ=="Unit":return None
        return value

    @classmethod
    def _wire_arg(cls,value,typ,cells):
        if len(cells)>=MAX_ABI_CELLS:raise ValueError("collection input cell limit exceeded")
        inner=_inner_list(typ)
        if inner is None:
            cells.append(cls._encode(value,typ));return
        if type(value) not in (list,tuple) or len(value)>MAX_LIST_ITEMS:
            raise ValueError("invalid collection kernel argument or list length")
        cells.append(len(value))
        for element in value:cls._wire_arg(element,inner,cells)

    @classmethod
    def _wire_result(cls,buffer,length,pos,typ):
        if pos>=length:raise RuntimeError("invalid collection result metadata")
        cell=buffer[pos];pos+=1
        inner=_inner_list(typ)
        if inner is None:return cls._decode(cell,typ),pos
        if not 0<=cell<=MAX_LIST_ITEMS or cell>length-pos:
            raise RuntimeError("invalid collection result length")
        values=[]
        for _ in range(cell):
            value,pos=cls._wire_result(buffer,length,pos,inner)
            values.append(value)
        return values,pos

    @staticmethod
    def _check_status(status):
        if status:
            raise RuntimeError({1:"integer overflow",2:"execution step budget exceeded",
                                3:"invalid kernel input",4:"division by zero",5:"non-finite floating-point result",
                                6:"call depth limit exceeded",7:"operand stack limit exceeded",8:"uncaught guest exception",
                                9:"native list allocation budget exceeded",10:"list index out of bounds",
                                11:"collection length limit exceeded",12:"collection output cell limit exceeded",
                                13:"record bounds exceeded",14:"record field index out of bounds",15:"record field type mismatch",16:"string byte limit exceeded",
                                20:"invalid collection",21:"map requires key/value pairs",22:"map contains duplicate key",
                                23:"map entry count limit",24:"set contains duplicate value",25:"set entry count limit",
                                26:"sorted collection keys must be strictly increasing",27:"sorted map key/value length mismatch",
                                28:"sorted collection entry count limit"}.get(status,"kernel execution failed"))

    def invoke(self,*args,steps=1_000_000,max_output_cells=None):
        if type(steps) is not int or not 1<=steps<=100_000_000 or len(args)!=self.argc:
            raise ValueError("invalid scalar kernel arguments or steps")
        if self.collection_abi:
            if max_output_cells is None:max_output_cells=MAX_ABI_CELLS if _inner_list(self.result_type) is not None else 1
            if type(max_output_cells) is not int or not 1<=max_output_cells<=MAX_ABI_CELLS:
                raise ValueError("invalid collection output cell limit")
            cells=[]
            for v,t in zip(args,self.parameter_types):self._wire_arg(v,t,cells)
            encoded=(C.c_int64*len(cells))(*cells)
            output=(C.c_int64*max_output_cells)()
            count=C.c_uint64()
            self._check_status(self._call(steps,encoded,len(cells),output,max_output_cells,C.byref(count)))
            if not 0<count.value<=max_output_cells:raise RuntimeError("invalid collection result metadata")
            result,pos=self._wire_result(output,count.value,0,self.result_type)
            if pos!=count.value:raise RuntimeError("invalid trailing collection result cells")
            return result
        if max_output_cells is not None:raise ValueError("output cell limit is for collection ABI only")
        encoded=[self._encode(v,t) for v,t in zip(args,self.parameter_types)]
        out=C.c_int64();self._check_status(self._call(steps,C.byref(out),*encoded))
        return self._decode(out.value,self.result_type)
