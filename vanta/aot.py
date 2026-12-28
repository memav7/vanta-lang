"""Experimental checked native-code backend (C++17 source lowering).

Supports statically checked scalar types, nested immutable scalar lists, Unit and approved native capabilities.
No arbitrary FFI, network, file or opaque data access. Uses trusted local
toolchain and generates native binaries; not a VM sandbox.
"""
from __future__ import annotations
from pathlib import Path
import shutil, subprocess, tempfile, os, shlex
from . import lang
from .bytecode import native_signatures
from .record_native import signatures as record_signatures
class AOTError(lang.VantaError): pass

TYPES={"RecordValue":"vr::Record","Float":"double","SortedInts":"va::SortedInts","Int":"va::I","Bool":"bool","String":"va::Text","Unit":"va::Unit","List[Int]":"va::L","Bytes":"vd::Bytes","PackedInts":"vd::Packed","PagedPacked":"vd::PagedPacked"}
DATA_NATIVE = {
    "sortedInts": (("List[Int]",),"SortedInts"), "sortedSearch": (("SortedInts","Int"),"Int"),
    "packedVectorAdd": (("PackedInts","PackedInts"),"PackedInts"),
    "packedDot": (("PackedInts","PackedInts"),"Int"),
    "packedParallelDot": (("PackedInts","PackedInts"),"Int"),
    "packedVectorSum": (("PackedInts",),"Int"),
    "packedVectorSumSquares": (("PackedInts",),"Int"),
    "simdBackend": ((),"String"),
    "packedSumWhere": (("PackedInts","PackedInts","Int","Int"), "Int"),
    "zstdCompress": (("Bytes","Int"), "Bytes"), "zstdDecompress": (("Bytes","Int"), "Bytes"),
    "packPages": (("PackedInts","Int","Int","Int"), "PagedPacked"),
    "pagedCount": (("PagedPacked",), "Int"), "pagedAt": (("PagedPacked","Int"), "Int"),
    "bytesFromHex": (("String",), "Bytes"), "bytesToHex": (("Bytes",), "String"),
    "asciiEncode": (("String",), "Bytes"), "asciiDecode": (("Bytes",), "String"),
    "latin1Encode": (("String",), "Bytes"), "latin1Decode": (("Bytes",), "String"),
    "utf8Encode": (("String",), "Bytes"), "utf8Decode": (("Bytes",), "String"),
    "byteLength": (("Bytes",), "Int"), "byteAt": (("Bytes","Int"), "Int"),
    "packInts": (("List[Int]",), "PackedInts"), "packedCount": (("PackedInts",), "Int"),
    "packedSum": (("PackedInts",), "Int"), "packedSumSquares": (("PackedInts",), "Int"),
    "packedWidth": (("PackedInts",), "Int"), "packedAt": (("PackedInts","Int"), "Int"),
    "packedToList": (("PackedInts",), "List[Int]"),
    "packedSerialize": (("PackedInts",), "Bytes"), "packedDeserialize": (("Bytes",), "PackedInts"),
    "gzipCompress": (("Bytes","Int"), "Bytes"), "gzipDecompress": (("Bytes","Int"), "Bytes"),
}
DATA_NATIVE.update(record_signatures())
AOT_NATIVE={"sortInts","binarySearch","topInts","parallelSquares","sumSquares","argInt","argInts"} | set(DATA_NATIVE)
def signatures():
    d=native_signatures()
    d.update({"sumSquares":lang.Native(("List[Int]",),"Int",lambda _:None),
              "argInt":lang.Native(("Int",),"Int",lambda _:None),
              "argInts":lang.Native((),"List[Int]",lambda:None)})
    d.update({name:lang.Native(params,result,lambda *_:None) for name,(params,result) in DATA_NATIVE.items()})
    return d

SCALAR_LISTS={"List[Int]","List[Bool]","List[Float]","List[String]"}
TYPES.update({"List[Bool]":"va::ScalarList<bool>","List[Float]":"va::ScalarList<double>","List[String]":"va::ScalarList<va::Text>"})
BORROWABLE=SCALAR_LISTS|{"RecordValue","SortedInts","String","List[Int]","Bytes","PackedInts","PagedPacked"}
# Keep the native packed Int-list representation at the leaf, recursively
# wrapping lists with an immutable shared handle. The nesting bound matches
# VBC's abstract verifier (16 list layers).
MAX_LIST_DEPTH=16

def list_depth(t):
    depth=0
    while t is not None and (inner:=lang._inner(t)) is not None:
        depth+=1
        if depth>MAX_LIST_DEPTH:raise AOTError("AOT list nesting limit exceeded")
        t=inner
    return depth if t in {"Int","Bool","Float","String","RecordValue"} else 0

def borrowable_type(t):
    return t in BORROWABLE or list_depth(t)>0

def param_type(t):
    return "const "+ct(t)+"&" if borrowable_type(t) else ct(t)

def ct(t):
    if t in TYPES:return TYPES[t]
    if list_depth(t)>0:
        return "va::ScalarList<"+ct(lang._inner(t))+">"
    raise AOTError(f"AOT subset does not support type {t}")

def integer(x):
    return "static_cast<va::I>(-9223372036854775807LL-1LL)" if x==-(2**63) else f"static_cast<va::I>({x}LL)"

class Lower:
    def __init__(self, funcs):
        self.funcs=funcs
        self.checker=lang.Checker(funcs, signatures())
        self.scopes=[]
        self.counter=0
        self.lines=[]
        self.level=0
        self.cleanup_depth=0
        self.linear_batch=None
    def fresh(self,p="v"):
        self.counter+=1;return f"{p}_{self.counter}"
    def emit(self,s):self.lines.append("    "*self.level+s)
    def scopes_in(self):
        self.scopes.append({});self.checker.scopes.append({})
    def scopes_out(self):
        self.scopes.pop();self.checker.scopes.pop()
    def bind(self,name,t,mutable):
        ct(t); n=self.fresh()
        self.scopes[-1][name]=n
        self.checker.scopes[-1][name]=lang.Binding(t,mutable)
        return n
    def name(self,name):
        for scope in reversed(self.scopes):
            if name in scope:return scope[name]
        raise AOTError("unresolved binding")
    def borrowable_name(self,e):
        return e.kind=="name" and not self.checker.lookup(e.value,e.token).mutable
    def reduction(self,s):
        # A single side-effect-free assignment in a typed Int list loop.
        # No arbitrary reassociation, no aliasing through mutable bindings.
        if len(s.body)!=1:return None
        stmt=s.body[0]
        if stmt.kind!="assign" or stmt.value==s.value:return None
        binding=self.checker.lookup(stmt.value,stmt.token)
        if binding.type!="Int" or not binding.mutable:return None
        e=stmt.expr
        if e.kind!="binary" or e.value!="+":return None
        a,b=e.children
        def name(x,n):return x.kind=="name" and x.value==n
        # Reversed addition is safe only for these exact Int names; no
        # expression is dropped/reordered and the checked prefix order is
        # unchanged. Use its own helper to retain general-loop fuel timing
        # if the full loop cannot fit in the remaining execution budget.
        if name(a,s.value) and name(b,stmt.value):
            return ("reduceSumReversed",stmt.value)
        if not name(a,stmt.value):return None
        if name(b,s.value):return ("reduceSum",stmt.value)
        if b.kind=="binary" and b.value=="*" and all(name(x,s.value) for x in b.children):
            return ("reduceSquares",stmt.value)
        return None
    def typ(self,e,expected=None):
        t=self.checker.expression(e,expected)
        if t=="List[?]" and expected and list_depth(expected):return expected
        ct(t);return t
    def expression(self,e,expected=None):
        t=self.typ(e,expected);kind=e.kind
        if kind=="literal":
            v=e.value
            if type(v) is int:return integer(v)
            if type(v) is float:return v.hex()
            if type(v) is bool:return "true" if v else "false"
            if type(v) is str:
                raw=v.encode("utf-8")
                if len(raw)>1_000_000:raise AOTError("string exceeds limit")
                return 'va::Text("'+''.join(f"\\x{b:02x}" for b in raw)+'",'+str(len(raw))+')'
            raise AOTError("unsupported AOT literal")
        if kind=="name":return self.name(e.value)
        if kind=="list":
            depth=list_depth(t)
            if not depth or len(e.children)>100000:raise AOTError("unsupported or oversized AOT list")
            elements="{"+",".join(self.expression(x,lang._inner(t)) for x in e.children)+"}"
            if depth>1 or lang._inner(t)=="RecordValue":return "va::nestedList<"+ct(lang._inner(t))+">("+elements+")"
            return ct(t)+elements
        if kind=="unary":
            a=self.expression(e.children[0])
            return f"va::neg({a})" if e.value=="-" else f"(!({a}))"
        if kind=="index":
            a=self.expression(e.children[0]);b=self.expression(e.children[1])
            return self.ordered([a,b],lambda x:f"va::index({x[0]},{x[1]})")
        if kind=="binary":
            a=self.expression(e.children[0]);b=self.expression(e.children[1]);op=e.value
            if op in {"&&","and","||","or"}:
                return f"(({a}) {'&&' if op in {'&&','and'} else '||'} ({b}))"
            if op in {"+","-","*","%","/"}:
                helper={"+":"add","-":"sub","*":"mul","%":"mod","/":"div"}[op]
                return self.ordered([a,b],lambda x:f"va::{helper}({x[0]},{x[1]})")
            if op in {"==","!=","<","<=",">",">="}:
                ta,tb=(self.typ(ch) for ch in e.children)
                if op in {"==","!="} and list_depth(ta)>1:
                    neg="!" if op=="!=" else ""
                    return self.ordered([a,b],lambda x:f"({neg}va::nestedEqual({x[0]},{x[1]}))")
                if {ta,tb}=={"Int","Float"}:
                    return self.ordered([a,b],lambda x:f"(vn::cmp({x[0]},{x[1]}) {op} 0)")
                return self.ordered([a,b],lambda x:f"({x[0]} {op} {x[1]})")
            raise AOTError("AOT operation not supported")
        if kind=="async_map":
            return "va::asyncMap("+self.expression(e.children[0],"List[Int]")+",vf_"+e.value+")"
        if kind=="call":
            name=e.value
            if name in {"print","len"}:
                params=[None]
                f="va::"+name
            elif name in AOT_NATIVE:
                params=signatures()[name].params
                f="va::"+name
            elif name in self.funcs:
                params=[t for _,t in self.funcs[name].params];f="vf_"+name
            else:raise AOTError("unapproved AOT capability")
            args=[self.expression(arg,param) for arg,param in zip(e.children,params)]
            return self.ordered(args,lambda x:f+"("+",".join(x)+")")
        raise AOTError(f"unsupported AOT expression {kind}")
    def ordered(self,args,call):
        if len(args)<=1:return call(args)
        # Preserve source evaluation order; the C++ optimizer can inline.
        ns=[self.fresh("tmp") for _ in args]
        declarations="".join(f"const auto& {n}={a};" for n,a in zip(ns,args))
        return "([&](){"+declarations+"return "+call(ns)+";}())"
    def block(self,body):
        self.emit("{");self.level+=1;self.scopes_in()
        for s in body:self.statement(s)
        self.scopes_out();self.level-=1;self.emit("}")
    def statement(self,s):
        self.emit("va::tick();")
        k=s.kind
        if k in {"let","var"}:
            name,annot=s.value;t=annot or self.typ(s.expr);ct(t)
            borrow=k=="let" and borrowable_type(t) and self.borrowable_name(s.expr)
            e=self.expression(s.expr,t);v=self.bind(name,t,k=="var")
            decl=param_type(t) if borrow else ('const ' if k=='let' else '')+ct(t)
            self.emit(f"{decl} {v} = {e};")
        elif k=="async_spawn":
            tmp=self.fresh("batch")
            e=self.expression(s.expr.children[0],"List[Int]")
            self.emit(f"auto {tmp}=va::startAsyncMap({e},vf_{s.expr.value});")
            self.linear_batch=tmp
        elif k=="async_join":
            if self.linear_batch is None:raise AOTError("await without a live task")
            v=self.bind(s.value,"List[Int]",False)
            self.emit(f"const va::L {v}={self.linear_batch}.join();")
            self.linear_batch=None
        elif k=="async_scope":
            tmp=self.fresh("batch")
            e=self.expression(s.expr.children[0],"List[Int]")
            self.emit(f"auto {tmp}=va::startAsyncMap({e},vf_{s.expr.value});")
            self.block(s.body)
            v=self.bind(s.value,"List[Int]",False)
            self.emit(f"const va::L {v}={tmp}.join();")
        elif k=="assign":
            self.emit(f"{self.name(s.value)} = {self.expression(s.expr,self.checker.lookup(s.value,s.token).type)};")
        elif k=="expr":self.emit(f"(void)({self.expression(s.expr)});")
        elif k=="return":
            value=self.expression(s.expr,self.checker.result) if s.expr else 'va::Unit{}'
            if self.cleanup_depth:
                self.emit(f"throw va::GuestReturn<{ct(self.checker.result)}>{{{value}}};")
            else:
                self.emit(f"return {value};")
        elif k=="throw":
            self.emit(f"throw va::GuestThrow{{{self.expression(s.expr)}}};")
        elif k=="try":
            caught=self.fresh("caught")
            self.emit("try");self.block(s.body)
            self.emit(f"catch(const va::GuestThrow& {caught}) {{")
            self.level+=1;self.scopes_in()
            v=self.bind(s.value,"Int",False)
            self.emit(f"const va::I {v} = {caught}.code;")
            for x in s.alternate:self.statement(x)
            self.scopes_out();self.level-=1;self.emit("}")
        elif k=="finally":
            self.emit("try")
            self.cleanup_depth+=1
            self.block(s.body)
            self.cleanup_depth-=1
            # Only explicitly thrown guest codes and language returns enter
            # cleanup. Fatal resource/security traps never run guest code.
            for typ in ("va::GuestThrow",f"va::GuestReturn<{ct(self.checker.result)}>"):
                self.emit(f"catch(const {typ}&) {{")
                self.level+=1;self.block(s.alternate);self.emit("throw;")
                self.level-=1;self.emit("}")
            self.block(s.alternate)
        elif k=="if":
            self.emit(f"if ({self.expression(s.expr)})");self.block(s.body)
            if s.alternate:self.emit("else");self.block(s.alternate)
        elif k=="while":
            self.emit(f"while ({self.expression(s.expr)})")
            self.emit("{");self.level+=1;self.scopes_in();self.emit("va::tick();")
            for x in s.body:self.statement(x)
            self.scopes_out();self.level-=1;self.emit("}")
        elif k=="for":
            collection_type=self.typ(s.expr)
            if not list_depth(collection_type):raise AOTError("AOT for requires a typed immutable list")
            element=lang._inner(collection_type)
            reduction=self.reduction(s) if element=="Int" else None
            if reduction:
                helper,acc=reduction
                self.emit(f"{self.name(acc)} = va::{helper}({self.name(acc)}, {self.expression(s.expr)});")
                return
            tmp=self.fresh("collection");e=self.expression(s.expr)
            ref="&" if self.borrowable_name(s.expr) else ""
            self.emit("{");self.level+=1;self.emit(f"const auto{ref} {tmp} = {e};")
            self.scopes_in();v=self.bind(s.value,element,False)
            self.emit(f"for(const {ct(element)} {v} : {tmp}) {{")
            self.level+=1;self.emit("va::tick();")
            for x in s.body:self.statement(x)
            self.level-=1;self.emit("}");self.scopes_out();self.level-=1;self.emit("}")
        else:raise AOTError(f"unsupported AOT statement {k}")
    def lower(self):
        self.emit('#include "aot.hpp"')
        self.emit("namespace va { struct GuestThrow { I code; }; template<class T> struct GuestReturn { T value; }; }")
        def has_finally(body):
            return any(s.kind=="finally" or has_finally(s.body) or has_finally(s.alternate) for s in body)
        for f in self.funcs.values():
            self.emit(f"{ct(f.result)} vf_{f.name}("+",".join(param_type(t) for _,t in f.params)+");")
        for f in self.funcs.values():
            self.scopes=[];self.checker.scopes=[];self.scopes_in();self.checker.result=f.result
            pars=[]
            for name,t in f.params:pars.append(param_type(t)+" "+self.bind(name,t,False))
            self.emit(f"{ct(f.result)} vf_{f.name}("+",".join(pars)+") {");self.level+=1
            self.emit("va::Frame frame;")
            wrapped=has_finally(f.body)
            if wrapped:self.emit("try {");self.level+=1
            for s in f.body:self.statement(s)
            if wrapped:
                self.level-=1
                self.emit(f"}} catch(const va::GuestReturn<{ct(f.result)}>& returned) {{return returned.value;}}")
            if f.result=="Unit":self.emit("return va::Unit{};")
            else:self.emit('throw va::Error("missing return");')
            self.level-=1;self.emit("}");self.scopes_out()
        self.emit('int main(int argc,char** argv) {')
        self.level+=1
        self.emit('va::argc=argc;va::argv=argv;')
        self.emit('try { (void)vf_main(); return 0; }')
        self.emit('catch(const va::GuestThrow&) {std::fputs("Vanta AOT rejected: uncaught guest exception\\n",stderr);return 1;}')
        self.emit('catch(const va::Error& e) {std::fprintf(stderr,"Vanta AOT rejected: %s\\n",e.what());return 1;}')
        self.emit('catch(const vr::Error& e) {std::fprintf(stderr,"Vanta record rejected: %s\\n",e.what());return 1;}')
        self.emit('catch(const vd::Error& e) {std::fprintf(stderr,"Vanta data rejected: %s\\n",e.what());return 1;}')
        self.emit('catch(...) {std::fputs("Vanta AOT rejected: native failure\\n",stderr);return 1;}')
        self.level-=1;self.emit("}")
        return "\n".join(self.lines)+"\n"

def emit_cpp(source):
    generated=Lower(lang.check(source,signatures())).lower()
    if "va::zstdCompress(" in generated or "va::zstdDecompress(" in generated:
        generated="#define VANTA_WITH_ZSTD 1\n"+generated
    return generated

def build_native(source,output,*,cxx=None,native_cpu=False):
    compiler=cxx or os.environ.get("CXX") or shutil.which("g++") or shutil.which("c++")
    if not compiler:raise AOTError("trusted C++ compiler unavailable")
    generated=emit_cpp(source)
    output=Path(output).absolute()
    output.parent.mkdir(parents=True,exist_ok=True)
    runtime=Path(__file__).resolve().parents[1]/"runtime"
    with tempfile.TemporaryDirectory(prefix="vanta-aot-",dir=output.parent) as t:
        src=Path(t)/"program.cpp";artifact=Path(t)/"native"
        src.write_text(generated)
        args=[compiler,"-std=c++17","-O3","-flto","-DNDEBUG","-pthread","-I",str(runtime)]
        args.extend(shlex.split(os.environ.get("CPPFLAGS","")))
        if native_cpu:args.append("-march=native")
        libraries=["-lz"]+ (["-lzstd"] if generated.startswith("#define VANTA_WITH_ZSTD") else [])
        result=subprocess.run(args+[str(src),"-o",str(artifact)]+shlex.split(os.environ.get("LDFLAGS",""))+libraries,capture_output=True,text=True,timeout=120)
        if result.returncode:raise AOTError("native C++ compilation failed: "+result.stderr[-1600:])
        os.replace(artifact,output)
    return output
