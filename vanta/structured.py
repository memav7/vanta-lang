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
OPTION_TYPES = {PREFIX+"option_"+t:t for t in SCALARS}
OPTION_NAMES = {t:n for n,t in OPTION_TYPES.items()}
ORDERED_MAP_TYPES={PREFIX+"sortedMap_"+k+"_"+v:(k,v) for k in SCALARS for v in SCALARS}
ORDERED_MAP_NAMES={p:n for n,p in ORDERED_MAP_TYPES.items()}
ORDERED_SET_TYPES={PREFIX+"sortedSet_"+k:k for k in SCALARS}
ORDERED_SET_NAMES={k:n for n,k in ORDERED_SET_TYPES.items()}
ORDERED_TYPES=set(ORDERED_MAP_TYPES)|set(ORDERED_SET_TYPES)
# These parameterized types already have checked scalar implementations. A
# dependent type spelling (e.g. Result[T,String]) exists only while parsing a
# generic template, and is replaced by a concrete nominal type before checking.
SCALAR_APPLICATIONS = {
    "Result": (2, RESULT_NAMES),
    "Option": (1, {(t,): n for t,n in OPTION_NAMES.items()}),
    "SortedMap": (2, ORDERED_MAP_NAMES),
    "SortedSet": (1, {(t,): n for t,n in ORDERED_SET_NAMES.items()}),
}
PARAMETRIC = {
    "Tuple": (("Int", "Int"), PAIR),
    "Result": (("Int", "Int"), RESULT),
    "Option": ((), None),
    "SortedMap": ((), None),
    "SortedSet": ((), None),
    "Map": (("Int", "Int"), MAP),
    "Set": (("Int",), SET),
}
MAX_FIELDS = 32
MAX_DECLS = 64
MAX_COLLECTION = 256
BUILTIN_TYPES = set(PARAMETRIC)
SIGNATURES = {
    "sortedMap": ((), None),
    "sortedMapFind": ((), None),
    "sortedMapContains": ((), None),
    "sortedSet": ((), None),
    "sortedSetContains": ((), None),
    "Some": ((), None),
    "None": ((), None),
    "isSome": ((), None),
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
                if name in SCALAR_APPLICATIONS:
                    arity, concrete = SCALAR_APPLICATIONS[name]
                    if len(args)==arity and "T" in args and all(a in (*SCALARS,"T") for a in args):
                        result=f"{name}[{','.join(args)}]"
                    else:
                        result=concrete.get(tuple(args))
                        if result is None:
                            raise l.ParseError(f"{t.location()}: invalid scalar parameters for {name}")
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
        Dependent scalar container/signature types are resolved before checking.
        No conditional constraints or runtime type erasure/inference.
        """
        def typ(t,chosen):
            if t is None:
                return None
            if t=="T":
                if chosen is None:
                    raise l.TypeError("T is valid only inside generic functions")
                return chosen
            inner=l._inner(t)
            if inner is not None:
                resolved=typ(inner,chosen)
                # AOT currently supports only one list level. Keep dependent
                # nested list types out of this cross-engine generic subset.
                if l._inner(inner) is not None and resolved!=inner:
                    raise l.TypeError("nested generic lists are not supported by AOT")
                return f"List[{resolved}]"
            for base,(_,concrete) in SCALAR_APPLICATIONS.items():
                prefix=base+"["
                if t.startswith(prefix) and t.endswith("]"):
                    args=tuple(typ(a,chosen) for a in t[len(prefix):-1].split(","))
                    resolved=concrete.get(args)
                    if resolved is None:
                        raise l.TypeError(f"invalid dependent scalar parameters for {base}")
                    return resolved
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
                binder=None
                if self.accept("("):
                    binder=self.need("id").value
                    self.need(")")
                case = (None,tag.value,binder)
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
        self.nominal = set(records) | set(enums) | SPECIAL | set(RESULT_TYPES) | set(OPTION_TYPES) | ORDERED_TYPES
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
        if typ in OPTION_TYPES:
            variants=("Some","None")
        if variants is None:
            self.err(stmt.token,"match accepts enum, Result or Option")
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
            builtin=typ in RESULT_TYPES or typ in OPTION_TYPES
            if typ in RESULT_TYPES:payload=RESULT_TYPES[typ][0 if tag=="Ok" else 1]
            elif typ in OPTION_TYPES:payload=OPTION_TYPES[typ] if tag=="Some" else None
            else:payload=self.enum_payloads.get((typ,tag))
            if (builtin and enum is not None) or (not builtin and enum!=typ) or (binder is None)!=(payload is None):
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
            if supplied in RESULT_TYPES and self.result in RESULT_TYPES and RESULT_TYPES[supplied][1]==RESULT_TYPES[self.result][1]:
                result=RESULT_TYPES[supplied][0]
            elif supplied in OPTION_TYPES and self.result in OPTION_TYPES:
                result=OPTION_TYPES[supplied]
            else:
                self.err(t,"? requires Result with the same error type, or an enclosing Option function")
        elif k=="tuple":
            for c in expr.children:
                self.require(self.expression(c),"Int",c.token)
            result=PAIR
        elif k=="call" and expr.value in ("Ok","Err"):
            result=expected if expected in RESULT_TYPES else RESULT
            typ=RESULT_TYPES[result][0 if expr.value=="Ok" else 1]
            if len(expr.children)!=1:self.err(t,"Result constructor requires exactly one argument")
            self.require(self.expression(expr.children[0],typ),typ,expr.children[0].token)
        elif k=="call" and expr.value in ("sortedMap","sortedSet"):
            is_map=expr.value=="sortedMap"
            if len(expr.children)!=(2 if is_map else 1):self.err(t,"sorted collection constructor argument count")
            wants=ORDERED_MAP_TYPES.get(expected,()) if is_map else ((ORDERED_SET_TYPES[expected],) if expected in ORDERED_SET_TYPES else ())
            ts=[]
            for i,child in enumerate(expr.children):
                want=f"List[{wants[i]}]" if wants else None
                supplied=self.expression(child,want)
                if want:self.require(supplied,want,child.token)
                scalar=l._inner(want if want else supplied)
                if scalar not in SCALARS:self.err(t,"sorted collections require scalar lists (empty lists need a type context)")
                ts.append(scalar)
            result=ORDERED_MAP_NAMES[tuple(ts)] if is_map else ORDERED_SET_NAMES[ts[0]]
        elif k=="call" and expr.value in ("sortedMapFind","sortedMapContains","sortedSetContains"):
            if len(expr.children)!=2:self.err(t,"sorted collection lookup requires two arguments")
            collection=self.expression(expr.children[0])
            if expr.value=="sortedSetContains":
                if collection not in ORDERED_SET_TYPES:self.err(t,"expected SortedSet")
                key=ORDERED_SET_TYPES[collection]
            else:
                if collection not in ORDERED_MAP_TYPES:self.err(t,"expected SortedMap")
                key,value=ORDERED_MAP_TYPES[collection]
            self.require(self.expression(expr.children[1],key),key,expr.children[1].token)
            result=OPTION_NAMES[value] if expr.value=="sortedMapFind" else "Bool"
        elif k=="call" and expr.value in ("Some","None"):
            if expr.value=="Some":
                if len(expr.children)!=1:self.err(t,"Some requires one argument")
                want=OPTION_TYPES.get(expected)
                payload=self.expression(expr.children[0],want)
                if want:self.require(payload,want,expr.children[0].token)
                result=OPTION_NAMES.get(payload)
                if result is None:self.err(t,"Some requires a scalar argument")
            else:
                if expr.children:self.err(t,"None requires no arguments")
                if expected not in OPTION_TYPES:self.err(t,"None requires an explicit Option type context")
                result=expected
        elif k=="call" and expr.value=="isSome":
            if len(expr.children)!=1 or self.expression(expr.children[0]) not in OPTION_TYPES:
                self.err(t,"isSome requires one Option argument")
            result="Bool"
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

def ordered_helpers(key,value):
    # The public constructor validates once; the inaccessible helpers build an
    # immutable balanced tree. Lookup does not repeat validation or walk
    # unrelated branches. A 1024-entry bound fits the record depth budget.
    suffix=key+"_"+value
    def less(a,b):
        return f"(!({a}) and ({b}))" if key=="Bool" else f"({a} < {b})"
    return f"""
fn __v8_sortedMapBuild_{suffix}(keys:List[{key}],vals:List[{value}],lo:Int,hi:Int)->RecordValue {{
    if lo>=hi {{return __v8_recPushInt(__v8_recEmpty(),0);}}
    var mid=lo;
    var remaining=hi-lo;
    while remaining>1 {{mid=mid+1;remaining=remaining-2;}}
    let a=__v8_recPush{key}(__v8_recPushInt(__v8_recEmpty(),1),keys[mid]);
    let b=__v8_recPush{value}(a,vals[mid]);
    let left=__v8_sortedMapBuild_{suffix}(keys,vals,lo,mid);
    let right=__v8_sortedMapBuild_{suffix}(keys,vals,mid+1,hi);
    return __v8_recPushRecord(__v8_recPushRecord(b,left),right);
}}
fn __v8_sortedMap_{suffix}(keys:List[{key}],vals:List[{value}])->RecordValue {{
    if len(keys)!=len(vals) {{__v8_collectionFail(7);}}
    if len(keys)>1024 {{__v8_collectionFail(8);}}
    var i=1;
    while i<len(keys) {{
        if !{less("keys[i-1]","keys[i]")} {{__v8_collectionFail(6);}}
        i=i+1;
    }}
    return __v8_sortedMapBuild_{suffix}(keys,vals,0,len(keys));
}}
fn __v8_sortedMapFind_{suffix}(m:RecordValue,k:{key})->RecordValue {{
    var node=m;
    while __v8_recGetInt(node,0)==1 {{
        let found=__v8_recGet{key}(node,1);
        if k==found {{return __v8_recPush{value}(__v8_recPushInt(__v8_recEmpty(),1),__v8_recGet{value}(node,2));}}
        if {less("k","found")} {{node=__v8_recGetRecord(node,3);}} else {{node=__v8_recGetRecord(node,4);}}
    }}
    return __v8_recPushInt(__v8_recEmpty(),0);
}}
"""

class Eraser:
    def __init__(self,checker):
        self.c=checker
        self.counter=0
        self.helper_names=set()
        self.ordered_pairs=set()
        self.ordered_sets=set()
        self.internal={}
        for name,fn in checker.funcs.items():
            if fn.result in checker.nominal or any(t in checker.nominal for _,t in fn.params):
                if name=="main":
                    raise l.TypeError("main may not expose a structured return")
                self.internal[name]=PREFIX+"internal_"+name
    def typ(self,t):
        if t in self.c.payload_enums or t in self.c.records or (t in RESULT_TYPES and t!=RESULT) or t in OPTION_TYPES or t in ORDERED_TYPES:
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
        if k=="call" and e.value in ("sortedMap","sortedSet","sortedMapFind","sortedMapContains","sortedSetContains"):
            args=tuple(self.expr(c) for c in e.children)
            typ=self.c.cache[id(e)] if e.value in ("sortedMap","sortedSet") else self.c.cache[id(e.children[0])]
            if typ in ORDERED_SET_TYPES:
                key=ORDERED_SET_TYPES[typ];value=key
                self.ordered_sets.add(key)
            else:key,value=ORDERED_MAP_TYPES[typ]
            self.ordered_pairs.add((key,value))
            if e.value in ("sortedMap","sortedSet"):
                return replace(e,value=typ,children=args)
            found=replace(e,value=PREFIX+"sortedMapFind_"+key+"_"+value,children=args)
            if e.value=="sortedMapFind":return found
            return binop(t,"==",self.tag(t,found,OPTION_NAMES[value]),lit(t,1))
        if k=="call" and e.value in ("Some","None"):
            typ=self.c.cache[id(e)]
            fields=[(lit(t,1 if e.value=="Some" else 0),"Int")]
            if e.value=="Some":fields.append((self.expr(e.children[0]),OPTION_TYPES[typ]))
            return self.record(t,fields)
        if k=="call" and e.value in ("isOk","isSome"):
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
                    fail=tmp
                    if rtype in RESULT_TYPES:
                        payload_type,err_type=RESULT_TYPES[rtype]
                        if rtype!=self.result:
                            error=self.payload(t,tmp,rtype,err_type)
                            fail=(l.Expr("list",t,children=(lit(t,0),error)) if self.result==RESULT else
                                  self.record(t,[(lit(t,0),"Int"),(error,err_type)]))
                    else:payload_type=OPTION_TYPES[rtype]
                    output.append(l.Stmt("if",t,expr=binop(t,"==",self.tag(t,tmp,rtype),lit(t,0)),body=(l.Stmt("return",t,expr=fail),)))
                    output.append(replace(s,value=value,expr=self.payload(t,tmp,rtype,payload_type)))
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
                if typ in RESULT_TYPES:payload_type=RESULT_TYPES[typ][0 if tag=="Ok" else 1]
                elif typ in OPTION_TYPES:payload_type=OPTION_TYPES[typ]
                else:payload_type=self.c.enum_payloads[typ,tag]
                b=(l.Stmt("let",token,(binder,self.typ(payload_type)),self.payload(token,tmp,typ,payload_type)),)+b
            tagnum=(1 if tag in ("Ok","Some") else 0) if typ in RESULT_TYPES or typ in OPTION_TYPES else variants.index(tag)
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
            self.result=fn.result
            out[emitted]=replace(fn,name=emitted,params=tuple((n,self.typ(t)) for n,t in fn.params),result=self.typ(fn.result),body=self.stmts(fn.body))
        helpers=l.Parser(_HELPERS).parse() if self.helper_names else {}
        for helper in sorted(self.helper_names):
            out[PREFIX+helper]=helpers[PREFIX+helper]
        for key,value in sorted(self.ordered_pairs):
            out.update(l.Parser(ordered_helpers(key,value)).parse())
        for key in sorted(self.ordered_sets):
            out.update(l.Parser(f"fn {PREFIX}sortedSet_{key}(xs:List[{key}])->RecordValue {{return {PREFIX}sortedMap_{key}_{key}(xs,xs);}}").parse())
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
