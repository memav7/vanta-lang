"""V0.8 statically checked nominal structured values lowered to core VBC 2.

No wire-layout exposure in the source language. The typed checker runs BEFORE
erasing nominal types; generated functions are unreachable by user identifiers.
Supports bounded heterogeneous records, bounded scalar payload enums and Result
values. Tuple/map/set remain Int-only. No implicit dynamic coercion.
"""
from __future__ import annotations

from dataclasses import replace
from . import lang as l
from .record_native import TYPE as RECORD_TYPE

PREFIX = "__v8_"
PAIR = PREFIX + "tuple"
RESULT = PREFIX + "result"
MAP = PREFIX + "map"
SET = PREFIX + "set"
SPECIAL = {PAIR, RESULT, MAP, SET}
SCALARS=("Int","Bool","Float","String")
RESULT_TYPES = {
    (RESULT if a==b=="Int" else PREFIX+"result_"+a+"_"+b):(a,b)
    for a in SCALARS for b in SCALARS
}
RESULT_NAMES = {p:n for n,p in RESULT_TYPES.items()}
PARAMETRIC = {
    "Tuple": (("Int", "Int"), PAIR),
    "Result": (("Int", "Int"), RESULT),
    "Map": (("Int", "Int"), MAP),
    "Set": (("Int",), SET),
}
MAX_FIELDS = 32
MAX_DECLS = 64
MAX_COLLECTION = 256
BUILTIN_TYPES = set(PARAMETRIC)
SIGNATURES = {
    "Ok": (("Int",), RESULT),
    "Err": (("Int",), RESULT),
    "isOk": ((RESULT,), "Bool"),
    "mapInts": (("List[Int]",), MAP),
    "mapGet": ((MAP, "Int"), RESULT),
    "mapContains": ((MAP, "Int"), "Bool"),
    "setInts": (("List[Int]",), SET),
    "setContains": ((SET, "Int"), "Bool"),
}

class Parser(l.Parser):
    def __init__(self, source):
        super().__init__(source)
        self.records = {}
        self.enums = {}
        self.enum_payloads = {}
        self.templates = {}
        for t in self.tokens:
            if t.kind == "id" and t.value.startswith(PREFIX):
                raise l.ParseError(f"{t.location()}: reserved implementation identifier")

    def type_name(self):
        t = self.need("id")
        name = t.value
        if name == RECORD_TYPE:
            raise l.ParseError(f"{t.location()}: reserved internal record type")
        if self.accept("[") or self.accept("<"):
            close = "]" if self.tokens[self.i-1].kind == "[" else ">"
            if name == "List":
                result = "List[" + self.type_name() + "]"
            elif name in PARAMETRIC:
                args = [self.type_name()]
                while self.accept(","):
                    args.append(self.type_name())
                wanted, result = PARAMETRIC[name]
                if name == "Result":
                    result=RESULT_NAMES.get(tuple(args))
                    if result is None:
                        raise l.ParseError(f"{t.location()}: Result supports scalar Int/Bool/Float/String parameters")
                elif tuple(args) != wanted:
                    raise l.ParseError(f"{t.location()}: supports {name}[{','.join(wanted)}] only")
            else:
                raise l.ParseError(f"{t.location()}: unknown parameterized type {name}")
            self.need(close)
            return result
        if name in BUILTIN_TYPES:
            raise l.ParseError(f"{t.location()}: {name} requires explicit type parameters")
        return name

    def declaration(self):
        kind = self.cur.kind
        self.i += 1
        name = self.need("id")
        if name.value in self.records or name.value in self.enums or len(self.records)+len(self.enums)>=MAX_DECLS:
            raise l.ParseError(f"{name.location()}: duplicate or excessive type declarations")
        self.need("{")
        entries = []
        seen = set()
        while self.cur.kind != "}":
            item = self.need("id")
            if item.value in seen or len(entries)>=MAX_FIELDS:
                raise l.ParseError(f"{item.location()}: duplicate or excessive members")
            seen.add(item.value)
            if kind in ("record", "struct"):
                self.need(":")
                t = self.type_name()
                entries.append((item.value,t))
            else:
                payload=None
                if self.accept("("):
                    payload=self.type_name()
                    self.need(")")
                self.enum_payloads[name.value,item.value]=payload
                entries.append(item.value)
            if not (self.accept(",") or self.accept(";")):
                break
        self.need("}")
        self.accept(";")
        if not entries:
            raise l.ParseError(f"{name.location()}: type must have members")
        (self.records if kind != "enum" else self.enums)[name.value] = tuple(entries)

    def parse(self):
        funcs = {}
        while self.cur.kind != "EOF":
            if self.cur.kind in ("record","struct","enum"):
                self.declaration()
                continue
            self.need("fn")
            name = self.need("id")
            generic = False
            if self.accept("["):
                if self.need("id").value != "T":
                    raise l.ParseError("generic function uses one type parameter T")
                self.need("]")
                generic = True
                if len(self.templates)>=MAX_DECLS:
                    raise l.ParseError("generic declaration limit exceeded")
            self.need("(")
            params = []
            if self.cur.kind != ")":
                while True:
                    p = self.need("id")
                    self.need(":")
                    params.append((p.value,self.type_name()))
                    if not self.accept(","):
                        break
            self.need(")")
            result = self.type_name() if self.accept("->") else "Unit"
            if name.value in funcs or name.value in self.templates:
                raise l.ParseError(f"{name.location()}: duplicate function {name.value}")
            fn=l.Function(name.value,name,tuple(params),result,self.block())
            (self.templates if generic else funcs)[name.value]=fn
        if set(self.templates)&(set(self.records)|set(self.enums)|set(SIGNATURES)|l._BUILTINS|{"main"}):
            raise l.TypeError("reserved generic function name")
        return self.specialize(funcs)

    def specialize(self,funcs):
        """Bounded eager monomorphization for all four scalar types.
        
        All specializations are checked, even if not referenced by main.
        No conditional constraints or runtime type erasure/inference.
        """
        def typ(t,chosen):
            if t=="T":
                if chosen is None:
                    raise l.TypeError("T is valid only inside generic functions")
                return chosen
            if t and "List[T]" in t:
                raise l.TypeError("nested generic type parameters are not supported in v0.8")
            return t
        def ex(e,chosen):
            if e is None:
                return None
            k,val=e.kind,e.value
            if k=="generic_call":
                f,t=val
                t=typ(t,chosen)
                if f not in self.templates or t not in SCALARS:
                    raise l.TypeError(f"{e.token.location()}: expected declared generic function instantiated with Int, Bool, Float or String")
                k,val="call",PREFIX+"generic_"+f+"_"+t
            elif k=="call" and val in self.templates:
                raise l.TypeError(f"{e.token.location()}: generic function requires explicit scalar type argument")
            return replace(e,kind=k,value=val,children=tuple(ex(c,chosen) for c in e.children))
        def block(ss,chosen):
            out=[]
            for s in ss:
                val=s.value
                if s.kind in ("let","var"):
                    val=(val[0],typ(val[1],chosen))
                elif s.kind=="match":
                    val=tuple((enum,tag,b,block(body,chosen),tok) for enum,tag,b,body,tok in val)
                out.append(replace(s,value=val,expr=ex(s.expr,chosen),body=block(s.body,chosen),alternate=block(s.alternate,chosen)))
            return tuple(out)
        def one(fn,chosen):
            n=fn.name if chosen is None else PREFIX+"generic_"+fn.name+"_"+chosen
            return replace(fn,name=n,params=tuple((k,typ(t,chosen)) for k,t in fn.params),result=typ(fn.result,chosen),body=block(fn.body,chosen))
        out={n:one(fn,None) for n,fn in funcs.items()}
        for name,fn in self.templates.items():
            for chosen in SCALARS:
                s=one(fn,chosen)
                out[s.name]=s
        return out

    def statement(self):
        token = self.accept("match")
        if token is None:
            return super().statement()
        expr = self.expression()
        self.need("{")
        cases = []
        while self.cur.kind != "}":
            if len(cases)>=MAX_FIELDS:
                raise l.ParseError("match case limit exceeded")
            tag = self.need("id")
            if self.accept("."):
                variant = self.need("id").value
                binder=None
                if self.accept("("):
                    binder=self.need("id").value
                    self.need(")")
                case = (tag.value,variant,binder)
            else:
                self.need("(")
                binder = self.need("id")
                self.need(")")
                case = (None,tag.value,binder.value)
            cases.append((*case,self.block(),tag))
            self.accept(",")
        self.need("}")
        return l.Stmt("match", token, value=tuple(cases), expr=expr)

class Checker(l.Checker):
    def __init__(self, funcs, natives, records, enums, enum_payloads):
        super().__init__(funcs,natives)
        self.records, self.enums = records,enums
        self.enum_payloads=enum_payloads
        self.payload_enums={enum for (enum,_),payload in enum_payloads.items() if payload is not None}
        self.nominal = set(records) | set(enums) | SPECIAL | set(RESULT_TYPES)
        self.allowed_propagate=None
        self.cache = {}
        self.calls = set()
        self.singleton_depth = 0
        reserved = {"T"} | set(self.types) | set(funcs) | set(natives) | set(SIGNATURES) | BUILTIN_TYPES | l._BUILTINS
        for name in (*records,*enums):
            if name in reserved:
                raise l.TypeError(f"structured type {name} is reserved or conflicts with a function")
        for name in set(funcs)|set(natives):
            if name in SIGNATURES:
                raise l.TypeError(f"reserved structured operation {name}")
        self.types.update(self.nominal)
        # Record layouts form an acyclic graph. Validate even unused declarations.
        def depth(typ,active):
            if typ in SCALARS:return 0
            if typ not in records:
                raise l.TypeError(f"unsupported record or enum field type {typ}")
            if typ in active:
                raise l.TypeError("recursive record layout is prohibited")
            d=1+max(depth(t,active|{typ}) for _,t in records[typ])
            if d>16:raise l.TypeError("record nesting exceeds limit")
            return d
        for r in records:depth(r,set())
        for (_, _),payload in enum_payloads.items():
            if payload is not None and depth(payload,set())>=16:
                raise l.TypeError("enum payload exceeds record nesting limit")

    def valid_type(self,t,token):
        inner=t
        while l._inner(inner) is not None:
            inner=l._inner(inner)
        if inner != t and inner in self.nominal:
            self.err(token,"nested structured list types are not supported in v0.8")
        super().valid_type(t,token)

    def statement(self,stmt):
        if stmt.kind != "match":
            prior=self.allowed_propagate
            self.allowed_propagate=(stmt.expr if stmt.kind in ("let","var") and stmt.expr.kind=="propagate" else None)
            try:
                return super().statement(stmt)
            finally:
                self.allowed_propagate=prior
        typ=self.expression(stmt.expr)
        variants=self.enums.get(typ)
        if typ in RESULT_TYPES:
            variants=("Ok","Err")
        if variants is None:
            self.err(stmt.token,"match accepts enum or Result")
        seen=set()
        returns=True
        singleton=len(variants)==1
        if singleton:
            self.singleton_depth+=1
            if self.singleton_depth>4:
                self.err(stmt.token,"singleton match nesting exceeds lowering limit")
        for enum,tag,binder,body,token in stmt.value:
            if tag not in variants or tag in seen:
                self.err(token,"unknown, duplicate or wrong-type match case")
            payload=RESULT_TYPES[typ][0 if tag=="Ok" else 1] if typ in RESULT_TYPES else self.enum_payloads.get((typ,tag))
            if (typ in RESULT_TYPES and enum is not None) or (typ not in RESULT_TYPES and enum!=typ) or (binder is None)!=(payload is None):
                self.err(token,"unknown, duplicate or wrong-type match case")
            seen.add(tag)
            self.scopes.append({binder:l.Binding(payload,False)} if binder else {})
            branch_returns=self.block(body,scoped=False)
            returns=returns and branch_returns
            self.scopes.pop()
        if seen!=set(variants):
            self.err(stmt.token,"match must cover every variant exactly once")
        if singleton:
            self.singleton_depth-=1
        return returns

    def expression(self,expr,expected=None):
        k,t=expr.kind,expr.token
        if k=="field":
            base=expr.children[0]
            if base.kind=="name" and base.value in self.enums and not any(base.value in scope for scope in self.scopes):
                if expr.value not in self.enums[base.value]:
                    self.err(t,"unknown enum variant")
                if self.enum_payloads[base.value,expr.value] is not None:
                    self.err(t,"enum variant requires one payload")
                result=base.value
            else:
                bt=self.expression(base)
                fields=dict(self.records[bt]) if bt in self.records else {"first":"Int","second":"Int"} if bt==PAIR else {}
                if expr.value not in fields:
                    self.err(t,"unknown structured field")
                result=fields[expr.value]
        elif k=="variant_call":
            base,*args=expr.children
            if base.kind!="name" or base.value not in self.enums or any(base.value in scope for scope in self.scopes):
                self.err(t,"expected a nominal enum variant constructor")
            payload=self.enum_payloads.get((base.value,expr.value))
            if payload is None or len(args)!=1:
                self.err(t,"enum variant requires exactly one declared payload")
            self.require(self.expression(args[0],payload),payload,args[0].token)
            result=base.value
        elif k=="propagate":
            if self.allowed_propagate is not expr:
                self.err(t,"? must be the complete right-hand side of a let or var binding")
            supplied=self.expression(expr.children[0])
            if supplied not in RESULT_TYPES or supplied!=self.result:
                self.err(t,"? requires the same Result type as the enclosing function")
            result=RESULT_TYPES[supplied][0]
        elif k=="tuple":
            for c in expr.children:
                self.require(self.expression(c),"Int",c.token)
            result=PAIR
        elif k=="call" and expr.value in ("Ok","Err"):
            result=expected if expected in RESULT_TYPES else RESULT
            typ=RESULT_TYPES[result][0 if expr.value=="Ok" else 1]
            if len(expr.children)!=1:self.err(t,"Result constructor requires exactly one argument")
            self.require(self.expression(expr.children[0],typ),typ,expr.children[0].token)
        elif k=="call" and expr.value=="isOk":
            if len(expr.children)!=1 or self.expression(expr.children[0]) not in RESULT_TYPES:
                self.err(t,"isOk requires one Result argument")
            result="Bool"
        elif k=="call" and (expr.value in SIGNATURES or expr.value in self.records):
            name=expr.value
            params,result=SIGNATURES[name] if name in SIGNATURES else (tuple(t for _,t in self.records[name]),name)
            if len(expr.children)!=len(params):
                self.err(t,f"{name} expects {len(params)} arguments")
            for i,(child,param) in enumerate(zip(expr.children,params)):
                if name in self.records and l._credential_name(self.records[name][i][0]) and child.kind=="literal" and type(child.value) is str:
                    self.err(child.token,"SEC-003: hardcoded credential field; use an approved credential capability")
                self.require(self.expression(child,param),param,child.token)
            self.calls.add(name)
        elif k=="binary" and expr.value in ("==","!="):
            a,b=(self.expression(c) for c in expr.children)
            if a in self.nominal or b in self.nominal:
                if a!=b or a not in self.enums or a in self.payload_enums:
                    self.err(t,"only the same enum type can be compared directly")
                result="Bool"
            else:
                if not (l._printable(a) and l._printable(b) and (a==b or {a,b}==l._NUMERIC)):
                    self.err(t,f"cannot compare {a} and {b}")
                result="Bool"
        else:
            result=super().expression(expr,expected)
        inner=result
        while l._inner(inner) is not None:
            inner=l._inner(inner)
        if inner!=result and inner in self.nominal:
            self.err(t,"nested structured list types are not supported in v0.8")
        self.cache[id(expr)]=result
        return result

def names_used(funcs):
    for fn in funcs.values():
        yield fn.name
        yield from (name for name,_ in fn.params)

def lit(token,v):
    return l.Expr("literal",token,v)
def index(token,expr,i):
    return l.Expr("index",token,children=(expr,lit(token,i)))
def binop(token,op,a,b):
    return l.Expr("binary",token,op,(a,b))
def name(token,s):
    return l.Expr("name",token,s)

_HELPERS = """
fn __v8_bool(b:Bool)->Int { if b {return 1;} else {return 0;} }
fn __v8_Ok(v:Int)->List[Int] { return [1,v]; }
fn __v8_Err(v:Int)->List[Int] { return [0,v]; }
fn __v8_isOk(r:List[Int])->Bool { return r[0]==1; }
fn __v8_mapInts(xs:List[Int])->List[Int] {
    if len(xs)>512 {return __v8_collectionFail(3);}
    if len(xs)%2 != 0 {return __v8_collectionFail(1);}
    var i=0;
    while i<len(xs) {
        var j=0;
        while j<i {
            if xs[i]==xs[j] {return __v8_collectionFail(2);}
            j=j+2;
        }
        i=i+2;
    }
    return xs;
}
fn __v8_mapGet(xs:List[Int],k:Int)->List[Int] {
    var i=0;
    while i<len(xs) {
        if xs[i]==k {return [1,xs[i+1]];}
        i=i+2;
    }
    return [0,k];
}
fn __v8_mapContains(xs:List[Int],k:Int)->Bool {
    var i=0;
    while i<len(xs) {
        if xs[i]==k {return true;}
        i=i+2;
    }
    return false;
}
fn __v8_setInts(xs:List[Int])->List[Int] {
    if len(xs)>256 {return __v8_collectionFail(5);}
    var i=0;
    while i<len(xs) {
        var j=0;
        while j<i {
            if xs[i]==xs[j] {return __v8_collectionFail(4);}
            j=j+1;
        }
        i=i+1;
    }
    return xs;
}
fn __v8_setContains(xs:List[Int],k:Int)->Bool {
    for x in xs { if x==k {return true;} }
    return false;
}
"""

class Eraser:
    def __init__(self,checker):
        self.c=checker
        self.counter=0
        self.helper_names=set()
        self.internal={}
        for name,fn in checker.funcs.items():
            if fn.result in checker.nominal or any(t in checker.nominal for _,t in fn.params):
                if name=="main":
                    raise l.TypeError("main may not expose a structured return")
                self.internal[name]=PREFIX+"internal_"+name
    def typ(self,t):
        if t in self.c.payload_enums or t in self.c.records or (t in RESULT_TYPES and t!=RESULT):
            return RECORD_TYPE
        if t in self.c.enums:
            return "Int"
        if t in SPECIAL:
            return "List[Int]"
        return t
    def core_field(self,token,record,field_index,typ):
        rt=self.typ(typ)
        suffix="Record" if rt==RECORD_TYPE else rt
        return l.Expr("call",token,PREFIX+"recGet"+suffix,(record,lit(token,field_index)))
    def record(self,token,fields):
        r=l.Expr("call",token,PREFIX+"recEmpty")
        for value,typ in fields:
            rt=self.typ(typ)
            suffix="Record" if rt==RECORD_TYPE else rt
            r=l.Expr("call",token,PREFIX+"recPush"+suffix,(r,value))
        return r
    def tag(self,token,expr,typ):
        if typ==RESULT:return index(token,expr,0)
        if self.typ(typ)==RECORD_TYPE:return self.core_field(token,expr,0,"Int")
        return expr
    def payload(self,token,expr,typ,payload_type):
        return index(token,expr,1) if typ==RESULT else self.core_field(token,expr,1,payload_type)
    def expr(self,e):
        k,t=e.kind,e.token
        if k=="tuple":
            return l.Expr("list",t,children=tuple(self.expr(c) for c in e.children))
        if k=="variant_call":
            base,arg=e.children
            tag=self.c.enums[base.value].index(e.value)
            typ=self.c.enum_payloads[base.value,e.value]
            return self.record(t,[(lit(t,tag),"Int"),(self.expr(arg),typ)])
        if k=="field":
            base=e.children[0]
            if id(base) not in self.c.cache:
                value=lit(t,self.c.enums[base.value].index(e.value))
                if base.value in self.c.payload_enums:
                    return self.record(t,[(value,"Int")])
                return value
            b=self.c.cache[id(base)]
            fields=self.c.records[b] if b in self.c.records else (("first","Int"),("second","Int"))
            i,typ=next((i,typ) for i,(key,typ) in enumerate(fields) if key==e.value)
            return self.core_field(t,self.expr(base),i,typ) if b in self.c.records else index(t,self.expr(base),i)
        if k=="call" and e.value in self.c.records:
            return self.record(t,[(self.expr(c),typ) for c,(_,typ) in zip(e.children,self.c.records[e.value])])
        if k=="call" and e.value in ("Ok","Err"):
            typ=self.c.cache[id(e)]
            if typ!=RESULT:
                tag=1 if e.value=="Ok" else 0
                return self.record(t,[(lit(t,tag),"Int"),(self.expr(e.children[0]),RESULT_TYPES[typ][0 if tag==1 else 1])])
        if k=="call" and e.value=="isOk":
            typ=self.c.cache[id(e.children[0])]
            return binop(t,"==",self.tag(t,self.expr(e.children[0]),typ),lit(t,1))
        if k=="call" and e.value in SIGNATURES:
            self.helper_names.add(e.value)
            return replace(e,value=PREFIX+e.value,children=tuple(self.expr(c) for c in e.children))
        if k=="call" and e.value in self.internal:
            return replace(e,value=self.internal[e.value],children=tuple(self.expr(c) for c in e.children))
        if k=="propagate":
            raise l.TypeError("internal propagation lowering escaped statement")
        return replace(e,children=tuple(self.expr(c) for c in e.children))
    def stmts(self,ss):
        output=[]
        for s in ss:
            if s.kind=="match":
                output.extend(self.match(s))
                continue
            value=s.value
            if s.kind in ("let","var"):
                if value[1] is not None:value=(value[0],self.typ(value[1]))
                if s.expr.kind=="propagate":
                    self.counter+=1
                    temp=PREFIX+"try_"+str(self.counter)
                    t=s.token
                    r=s.expr.children[0]
                    rtype=self.c.cache[id(r)]
                    tmp=name(t,temp)
                    output.append(l.Stmt("let",t,(temp,self.typ(rtype)),self.expr(r)))
                    output.append(l.Stmt("if",t,expr=binop(t,"==",self.tag(t,tmp,rtype),lit(t,0)),body=(l.Stmt("return",t,expr=tmp),)))
                    output.append(replace(s,value=value,expr=self.payload(t,tmp,rtype,RESULT_TYPES[rtype][0])))
                    continue
            output.append(replace(s,value=value,expr=self.expr(s.expr) if s.expr else None,
                                  body=self.stmts(s.body),alternate=self.stmts(s.alternate)))
        return tuple(output)
    def match(self,s):
        t=s.token
        self.counter+=1
        temp=PREFIX+"match_"+str(self.counter)
        typ=self.c.cache[id(s.expr)]
        tmp=name(t,temp)
        declaration=l.Stmt("let",t,(temp,self.typ(typ)),self.expr(s.expr))
        tagvalue=self.tag(t,tmp,typ)
        variants=self.c.enums.get(typ)
        chain=None
        for enum,tag,binder,body,token in reversed(s.value):
            b=self.stmts(body)
            if binder:
                payload_type=RESULT_TYPES[typ][0 if tag=="Ok" else 1] if typ in RESULT_TYPES else self.c.enum_payloads[typ,tag]
                b=(l.Stmt("let",token,(binder,self.typ(payload_type)),self.payload(token,tmp,typ,payload_type)),)+b
            tagnum=(1 if tag=="Ok" else 0) if typ in RESULT_TYPES else variants.index(tag)
            if chain is None:
                chain=b
            else:
                chain=(l.Stmt("if",token,expr=binop(token,"==",tagvalue,lit(token,tagnum)),body=b,alternate=chain),)
        if len(s.value)==1:
            chain=(l.Stmt("if",t,expr=lit(t,True),body=chain,alternate=chain),)
        return (declaration,)+chain
    def lower(self,funcs):
        out={}
        for key,fn in funcs.items():
            emitted=self.internal.get(key,key)
            out[emitted]=replace(fn,name=emitted,params=tuple((n,self.typ(t)) for n,t in fn.params),result=self.typ(fn.result),body=self.stmts(fn.body))
        helpers=l.Parser(_HELPERS).parse() if self.helper_names else {}
        for helper in sorted(self.helper_names):
            out[PREFIX+helper]=helpers[PREFIX+helper]
        return out

def check_structured(source,natives):
    parser=Parser(source)
    funcs=parser.parse()
    if set(parser.templates)&set(natives):
        raise l.TypeError("generic function conflicts with native capability")
    checker=Checker(funcs,natives,parser.records,parser.enums,parser.enum_payloads)
    checker.validate()
    # Run the existing verifier/checker on the erased IR AST, preserving the
    # original frontend restrictions and independently validating all helpers.
    erased=Eraser(checker).lower(funcs)
    l.Checker(erased,natives).validate()
    return erased
