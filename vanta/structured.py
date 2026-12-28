"""V0.8 statically checked nominal structured values lowered to core VBC 2.

No wire-layout exposure in the source language. The typed checker runs BEFORE
erasing nominal types; generated functions are unreachable by user identifiers.
Supports bounded heterogeneous records, bounded scalar payload enums and Result
values. Tuple/map/set remain Int-only. No implicit dynamic coercion.
"""
from __future__ import annotations

from dataclasses import replace
from itertools import product
from hashlib import sha256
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
MAX_GENERIC_PARAMETERS = 4
MAX_DOMAIN_MEMBERS = 8
MAX_SPECIALIZED_FUNCTIONS = 512
MAX_SPECIALIZED_NODES = 200_000
MAX_CLOSURES = 128
MAX_CAPTURES = 8
MAX_CLOSURE_PARAMETERS = 16
MAX_FUNCTION_TYPES = 64
MAX_STRUCTURED_TYPES = 160
# Explicit type categories; bounded monomorphization still checks all selected cases.
CONSTRAINTS = {"Scalar": SCALARS, "Numeric": ("Int","Float"),
               "Ordered": ("Int","Float","String"), "Equatable": SCALARS}

def specialized_identifier(kind,name,args):
    # Preserve short scalar and nominal names for stable artifacts. Deeply
    # nested nominal/list arguments must not exceed the VBC identifier cap.
    encoded="_".join(t if t in SCALARS else "X"+t.encode("utf-8").hex() for t in args)
    candidate=f"{PREFIX}{kind}_{name}_{encoded}"
    if len(candidate)<=128:return candidate
    digest=sha256(repr((kind,name,tuple(args))).encode("utf-8")).hexdigest()
    return f"{PREFIX}{kind}_H{digest}"

def type_arguments(t,base):
    if not t.startswith(base+"[") or not t.endswith("]"): return None
    result=[]; depth=0; start=len(base)+1
    for i in range(start,len(t)-1):
        if t[i]=="[": depth+=1
        elif t[i]=="]": depth-=1
        elif t[i]=="," and depth==0:
            result.append(t[start:i]);start=i+1
    result.append(t[start:-1]);return tuple(result)

def fn_type(params,result):
    return "Fn["+ ",".join((*params,result))+"]"

def fn_signature(t):
    args=type_arguments(t,"Fn")
    return (args[:-1],args[-1]) if args else None
BUILTIN_TYPES = set(PARAMETRIC)|{"Fn"}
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
        self.type_params = ()
        self.generic_param_names={"T","U"}
        self.closure_names=set()
        self.constraints={}
        self.domains=dict(CONSTRAINTS)
        self.record_templates={}
        self.enum_templates={}
        self.fn_types=set()
        self.structured_map_types={}
        self.structured_option_types={}
        self.closures={}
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
            elif name == "Fn":
                args = [self.type_name()]
                while self.accept(","):
                    if len(args)>MAX_CLOSURE_PARAMETERS:
                        raise l.ParseError("function type parameter limit exceeded")
                    args.append(self.type_name())
                result = fn_type(tuple(args[:-1]),args[-1])
                self.fn_types.add(result)
                if len(self.fn_types)>MAX_FUNCTION_TYPES:raise l.ParseError("function type limit exceeded")
            elif name in self.record_templates or name in self.enum_templates:
                args=[self.type_name()]
                while self.accept(","):
                    if len(args)>=MAX_GENERIC_PARAMETERS:raise l.ParseError("at most four generic nominal arguments")
                    args.append(self.type_name())
                result=f"{name}[{','.join(args)}]"
            elif name in PARAMETRIC:
                args = [self.type_name()]
                while self.accept(","):
                    args.append(self.type_name())
                wanted, result = PARAMETRIC[name]
                if name in SCALAR_APPLICATIONS:
                    arity, concrete = SCALAR_APPLICATIONS[name]
                    if (len(args)==arity and any(a in self.type_params for a in args)
                            and all(a in (*SCALARS,*self.type_params) for a in args)):
                        result=f"{name}[{','.join(args)}]"
                    else:
                        result=concrete.get(tuple(args))
                        # Record-backed values can be stored without changing
                        # the core ABI. Validate nominal definitions in Checker
                        # after parsing, including forward-declared records.
                        if result is None and len(args)==arity and name in ("SortedMap","Option"):
                            key=args[0] if name=="SortedMap" else None
                            value=args[-1]
                            if (key is None or key in SCALARS) and value not in SCALARS and l._inner(value) is None:
                                result=f"{name}[{','.join(args)}]"
                                if name=="SortedMap":
                                    self.structured_map_types[result]=tuple(args)
                                else:self.structured_option_types[result]=value
                                if len(self.structured_map_types)+len(self.structured_option_types)>MAX_STRUCTURED_TYPES:
                                    raise l.ParseError("structured collection type limit exceeded")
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

    def generic_parameters(self):
        names=[];bounds=[]
        reserved=set(l._BASE)|BUILTIN_TYPES|set(self.domains)|set(self.records)|set(self.enums)|set(self.record_templates)|set(self.enum_templates)
        while True:
            parameter=self.need("id")
            if not parameter.value[0].isupper() or parameter.value in reserved or parameter.value in names:
                raise l.ParseError(f"{parameter.location()}: invalid or duplicate generic parameter")
            names.append(parameter.value)
            bound=self.need("id").value if self.accept(":") else "Scalar"
            if bound not in self.domains:raise l.ParseError(f"unknown scalar constraint {bound}")
            bounds.append(self.domains[bound])
            if not self.accept(","):break
            if len(names)>=MAX_GENERIC_PARAMETERS:raise l.ParseError("at most four generic parameters")
        self.need("]")
        self.generic_param_names.update(names)
        return tuple(names),tuple(bounds)

    def constraint_declaration(self):
        self.i+=1
        name=self.need("id")
        if name.value in self.generic_param_names or name.value in l._BASE or name.value in BUILTIN_TYPES or name.value in self.domains or name.value in self.records or name.value in self.enums or name.value in self.record_templates or name.value in self.enum_templates or len(self.domains)>=MAX_DECLS:
            raise l.ParseError("duplicate, reserved or excessive constraint declarations")
        self.need("=")
        # Normalize concrete instantiations to the same bounded identifier as lowering.
        def concrete(t,depth=0):
            if depth>16:raise l.TypeError("constraint type nesting exceeds limit")
            inner=l._inner(t)
            if inner is not None:return "List["+concrete(inner,depth+1)+"]"
            if t in SCALARS or t in self.records or t in self.enums:return t
            for base,(params,bounds,_) in {**self.record_templates,**self.enum_templates}.items():
                args=type_arguments(t,base)
                if args is not None:
                    args=tuple(concrete(a,depth+1) for a in args)
                    if len(args)!=len(params) or any(a not in b for a,b in zip(args,bounds)):
                        raise l.TypeError(f"invalid constrained type arguments for {base}")
                    return specialized_identifier("enum" if base in self.enum_templates else "record",base,args)
            raise l.TypeError(f"constraint member {t} must be a scalar or previously declared nominal type, or a list thereof")
        if self.cur.kind=="id" and self.cur.value=="fields":
            self.i+=1;self.need("{")
            fields={}
            while True:
                tag=self.need("id").value
                if tag in fields or len(fields)>=MAX_FIELDS:raise l.ParseError("duplicate or excessive structural constraint fields")
                self.need(":")
                fields[tag]=concrete(self.type_name())
                if not self.accept(","):break
            self.need("}")
            def matches(record):
                actual=dict(record)
                for key,expected in fields.items():
                    if key not in actual:return False
                    try:
                        if concrete(actual[key])!=expected:return False
                    except l.TypeError:
                        return False
                return True
            members=tuple(n for n,record in self.records.items() if matches(record))
        elif self.cur.kind=="id" and self.cur.value in ("all","any"):
            op=self.cur.value;self.i+=1;self.need("(")
            domains=[]
            while True:
                member=self.need("id").value
                if member not in self.domains:raise l.ParseError(f"unknown scalar constraint {member}")
                if len(domains)>=MAX_DOMAIN_MEMBERS:raise l.ParseError("constraint composition limit exceeded")
                domains.append(self.domains[member])
                if not self.accept(","):break
            self.need(")")
            if len(domains)<2:raise l.ParseError("constraint composition requires at least two domains")
            if op=="all":members=tuple(t for t in domains[0] if all(t in d for d in domains[1:]))
            else:members=tuple(dict.fromkeys(t for d in domains for t in d))
        else:
            self.need("[")
            raw=[self.type_name()]
            while self.accept(","):
                if len(raw)>=MAX_DOMAIN_MEMBERS:raise l.ParseError("constraint member limit exceeded")
                raw.append(self.type_name())
            self.need("]")
            members=tuple(concrete(t) for t in raw)
        self.need(";")
        if not members or len(members)>MAX_DOMAIN_MEMBERS:raise l.TypeError("constraint domain must contain one to eight types")
        if len(set(members))!=len(members):raise l.ParseError("duplicate constraint member")
        self.domains[name.value]=members

    def declaration(self):
        kind = self.cur.kind
        self.i += 1
        name = self.need("id")
        if name.value in self.generic_param_names or name.value in self.records or name.value in self.enums or name.value in self.record_templates or name.value in self.enum_templates or name.value in self.domains or len(self.records)+len(self.enums)+len(self.record_templates)+len(self.enum_templates)>=MAX_DECLS:
            raise l.ParseError(f"{name.location()}: duplicate or excessive type declarations")
        generic=()
        if self.accept("["):
            generic,bounds=self.generic_parameters()
            if name.value in generic:raise l.ParseError("generic parameter conflicts with its nominal type")
            self.type_params=generic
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
                if generic:entries.append((item.value,payload))
                else:
                    self.enum_payloads[name.value,item.value]=payload
                    entries.append(item.value)
            if not (self.accept(",") or self.accept(";")):
                break
        self.need("}")
        self.accept(";")
        if not entries:
            raise l.ParseError(f"{name.location()}: type must have members")
        if generic:
            target=self.enum_templates if kind=="enum" else self.record_templates
            target[name.value]=(generic,bounds,tuple(entries))
        else:(self.records if kind != "enum" else self.enums)[name.value] = tuple(entries)
        self.type_params=()

    def parse(self):
        funcs = {}
        while self.cur.kind != "EOF":
            if self.cur.kind=="id" and self.cur.value=="constraint":
                self.constraint_declaration()
                continue
            if self.cur.kind in ("record","struct","enum"):
                self.declaration()
                continue
            self.need("fn")
            name = self.need("id")
            generic = ()
            if self.accept("["):
                generic,bounds=self.generic_parameters()
                if len(self.templates)>=MAX_DECLS:
                    raise l.ParseError("generic declaration limit exceeded")
            self.type_params=generic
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
            if generic:
                self.templates[name.value]=(generic,fn)
                self.constraints[name.value]=tuple(bounds)
            else:
                funcs[name.value]=fn
            self.type_params=()
        nominal_templates={**self.record_templates,**self.enum_templates}
        if set(self.templates)&set(nominal_templates) or (set(self.templates)|set(nominal_templates))&(set(funcs)|set(self.records)|set(self.enums)|set(SIGNATURES)|l._BUILTINS|{"main"}):
            raise l.TypeError("reserved generic function name")
        specialized=self.specialize(funcs)
        return self.lift_closures(specialized) if self.closure_names else specialized

    def specialize(self,funcs):
        """Bounded eager monomorphization across one or two scalar parameters.

        All finite Cartesian-product specializations are checked, even unused
        ones. Inference selects only a unique candidate from known argument
        types; the ordinary checker still validates the complete call.
        """
        projected=len(funcs)+sum(len(list(product(*self.constraints[n]))) for n in self.templates)
        if self.templates and projected>MAX_SPECIALIZED_FUNCTIONS:
            raise l.TypeError("generic specialization function limit exceeded")
        nominal_templates={**self.record_templates,**self.enum_templates}
        record_count=sum(len(list(product(*bounds))) for _,bounds,_ in nominal_templates.values())
        if record_count+len(self.records)+len(self.enums)>MAX_STRUCTURED_TYPES:
            raise l.TypeError("generic nominal specialization limit exceeded")
        nodes=0
        def record_name(f,args):
            return specialized_identifier("enum" if f in self.enum_templates else "record",f,args)
        def charge(chosen):
            nonlocal nodes
            if chosen:
                nodes+=1
                if nodes>MAX_SPECIALIZED_NODES:
                    raise l.TypeError("generic specialization node limit exceeded")
        def typ(t,chosen):
            if t is None:
                return None
            if t in chosen:
                return chosen[t]
            if t in self.generic_param_names:
                raise l.TypeError(f"{t} is valid only inside its generic template")
            function=fn_signature(t)
            if function:
                args,result=function
                resolved=fn_type(tuple(typ(a,chosen) for a in args),typ(result,chosen))
                self.fn_types.add(resolved)
                if len(self.fn_types)>MAX_FUNCTION_TYPES:raise l.TypeError("function type limit exceeded")
                return resolved
            inner=l._inner(t)
            if inner is not None:
                resolved=typ(inner,chosen)
                return f"List[{resolved}]"
            for base,(params,bounds,_) in nominal_templates.items():
                args=type_arguments(t,base)
                if args is not None:
                    args=tuple(typ(a,chosen) for a in args)
                    if len(args)!=len(params) or any(a not in b for a,b in zip(args,bounds)):
                        raise l.TypeError(f"invalid constrained type arguments for {base}")
                    return record_name(base,args)
            for base,(_,concrete) in SCALAR_APPLICATIONS.items():
                prefix=base+"["
                if t.startswith(prefix) and t.endswith("]"):
                    args=tuple(typ(a,chosen) for a in type_arguments(t,base))
                    resolved=concrete.get(args)
                    if resolved is None:
                        if base in ("Option","SortedMap") and (base=="Option" or args[0] in SCALARS) and l._inner(args[-1]) is None:
                            name=f"{base}[{','.join(args)}]"
                            if base=="Option":self.structured_option_types[name]=args[-1]
                            else:self.structured_map_types[name]=args
                            if len(self.structured_map_types)+len(self.structured_option_types)>MAX_STRUCTURED_TYPES:
                                raise l.TypeError("structured collection type limit exceeded")
                            return name
                        raise l.TypeError(f"invalid dependent scalar parameters for {base}")
                    return resolved
            return t
        def specialize_name(f,args):
            return specialized_identifier("generic",f,args)
        inference_checks=0
        guess_checks=0
        specialized_results={}
        def guess(e,env):
            nonlocal guess_checks
            if e is None:return None
            if self.templates:
                guess_checks+=1
                if guess_checks>MAX_SPECIALIZED_NODES:raise l.TypeError("generic inference expression limit exceeded")
            if e.kind=="literal":return {int:"Int",bool:"Bool",float:"Float",str:"String"}.get(type(e.value))
            if e.kind=="name":return env.get(e.value)
            if e.kind=="list" and e.children:
                kinds={guess(c,env) for c in e.children}
                if len(kinds)==1 and None not in kinds:return f"List[{next(iter(kinds))}]"
            if e.kind=="index":
                container=guess(e.children[0],env)
                return l._inner(container) if container else None
            if e.kind in ("field","variant_call"):
                base=e.children[0]
                if base.kind=="name" and base.value in self.enums and base.value not in env:
                    return base.value if e.value in self.enums[base.value] else None
                if e.kind=="field":
                    actual=guess(base,env)
                    if actual in self.records:return dict(self.records[actual]).get(e.value)
            if e.kind=="unary":
                actual=guess(e.children[0],env)
                if e.value in ("!","not"):return "Bool" if actual=="Bool" else None
                return actual if actual in ("Int","Float") else None
            if e.kind=="binary":
                a,b=(guess(c,env) for c in e.children)
                op=e.value
                if op in ("==","!=","<","<=",">",">=","and","or","&&","||"):return "Bool" if a and b else None
                if a==b=="String" and op=="+":return "String"
                if a in ("Int","Float") and b in ("Int","Float"):
                    if op=="%":return "Int" if a==b=="Int" else None
                    return "Float" if op=="/" or "Float" in (a,b) else "Int"
            if e.kind=="call":
                if e.value in env:
                    sig=fn_signature(env[e.value]) if env[e.value] else None
                    return sig[1] if sig else None
                if e.value in self.records:return e.value
                if e.value in funcs:return typ(funcs[e.value].result,{})
                if e.value in specialized_results:return specialized_results[e.value]
                if e.value=="len":return "Int"
            return None
        def ex(e,chosen,env,expected=None):
            nonlocal inference_checks
            if e is None:return None
            charge(chosen)
            k,val=e.kind,e.value
            children=tuple(ex(c,chosen,env) for c in e.children)
            if k=="call" and val in self.templates and val not in env:
                params,fn=self.templates[val]
                known=tuple(guess(c,env) for c in children)
                candidates=[]
                for args in product(*self.constraints[val]):
                    inference_checks+=1
                    if inference_checks>MAX_SPECIALIZED_NODES:raise l.TypeError("generic inference limit exceeded")
                    chosen_args=dict(zip(params,args))
                    if (len(known)==len(fn.params)
                            and all(a is None or a==typ(t,chosen_args) for a,(_,t) in zip(known,fn.params))
                            and (expected is None or expected==typ(fn.result,chosen_args))):
                        candidates.append(args)
                if len(candidates)!=1:
                    raise l.TypeError(f"{e.token.location()}: generic inference requires a unique constrained type; provide explicit arguments")
                k,val="generic_call",(val,candidates[0])
            if k=="generic_enum":
                f,args=val
                params,bounds,_=self.enum_templates[f]
                args=tuple(typ(t,chosen) for t in args)
                if len(args)!=len(params) or any(t not in b for t,b in zip(args,bounds)):
                    raise l.TypeError(f"invalid constrained type arguments for {f}")
                k,val="name",record_name(f,args)
            if k=="generic_call":
                f,args=val
                args=tuple(typ(t,chosen) for t in args)
                if f in self.record_templates:
                    params,bounds,_=self.record_templates[f]
                    if len(args)!=len(params) or any(t not in b for t,b in zip(args,bounds)):
                        raise l.TypeError(f"invalid constrained type arguments for {f}")
                    k,val="call",record_name(f,args)
                elif (f not in self.templates or len(args)!=len(self.templates[f][0])
                        or any(t not in allowed for t,allowed in zip(args,self.constraints.get(f,())))):
                    raise l.TypeError(f"{e.token.location()}: expected declared generic function instantiated with matching constrained scalar type arguments")
                else:k,val="call",specialize_name(f,args)
            return replace(e,kind=k,value=val,children=children)
        def block(ss,chosen,outer,result):
            env=dict(outer)
            out=[]
            for s in ss:
                charge(chosen)
                val=s.value
                body_env=dict(env);alt_env=dict(env)
                if s.kind in ("let","var"):
                    val=(val[0],typ(val[1],chosen))
                expected=val[1] if s.kind in ("let","var") else result if s.kind=="return" else None
                expr=ex(s.expr,chosen,env,expected)
                child_result=result
                if s.kind in ("let","var"):
                    env[val[0]]=val[1] or guess(expr,env)
                elif s.kind=="closure":
                    name,params,result,captures,first_class=val
                    val=(name,tuple((n,typ(t,chosen)) for n,t in params),
                         typ(result,chosen),tuple((n,typ(t,chosen)) for n,t in captures),first_class)
                    body_env=dict((*val[1],*val[3]))
                    child_result=val[2]
                    env[name]=fn_type(tuple(t for _,t in val[1]),val[2])
                elif s.kind=="match":
                    actual=guess(expr,env)
                    val=tuple((typ(enum,chosen),tag,b,block(body,chosen,{**env,**({b:self.enum_payloads.get((actual,tag))} if b else {})},result),tok) for enum,tag,b,body,tok in val)
                elif s.kind=="for":
                    collection=guess(expr,env)
                    body_env[val]=l._inner(collection) if collection else None
                elif s.kind=="try":
                    alt_env[val]="Int"
                elif s.kind in ("async_scope","async_join"):
                    # Result is bound after scope body/join, not inside it.
                    env[val]="List[Int]"
                out.append(replace(s,value=val,expr=expr,body=block(s.body,chosen,body_env,child_result),alternate=block(s.alternate,chosen,alt_env,result)))
            return tuple(out)
        def one(fn,chosen):
            n=specialize_name(fn.name,tuple(chosen.values())) if chosen else fn.name
            params=tuple((k,typ(t,chosen)) for k,t in fn.params)
            result=typ(fn.result,chosen)
            return replace(fn,name=n,params=params,result=result,body=block(fn.body,chosen,dict(params),result))
        # Instantiate every permitted record layout, even if never used.
        # Layout validation subsequently rejects cycles and unsupported fields.
        for name,(params,bounds,fields) in self.record_templates.items():
            for args in product(*bounds):
                concrete=record_name(name,args)
                if concrete in self.records:raise l.TypeError("generic record specialization name collision")
                chosen=dict(zip(params,args))
                self.records[concrete]=tuple((n,typ(t,chosen)) for n,t in fields)
        for name,(params,bounds,variants) in self.enum_templates.items():
            for args in product(*bounds):
                concrete=record_name(name,args)
                if concrete in self.enums:raise l.TypeError("generic enum specialization name collision")
                chosen=dict(zip(params,args))
                self.enums[concrete]=tuple(n for n,_ in variants)
                for n,t in variants:self.enum_payloads[concrete,n]=typ(t,chosen)
        for name,fields in list(self.records.items()):
            self.records[name]=tuple((n,typ(t,{})) for n,t in fields)
        for key,value in list(self.enum_payloads.items()):
            self.enum_payloads[key]=typ(value,{})
        for name,(params,fn) in self.templates.items():
            for args in product(*self.constraints[name]):
                specialized_results[specialize_name(name,args)]=typ(fn.result,dict(zip(params,args)))
        out={n:one(fn,{}) for n,fn in funcs.items()}
        for name,(params,fn) in self.templates.items():
            for args in product(*self.constraints[name]):
                s=one(fn,dict(zip(params,args)))
                if s.name in out:
                    raise l.TypeError("generic specialization name collision")
                out[s.name]=s
        return out

    def lift_closures(self,funcs):
        """Lift explicitly typed, non-escaping local closures before checking.

        A declaration becomes immutable capture snapshots in its lexical
        block. Each direct call is rewritten to a hidden function, with
        capture snapshots prepended as parameters. User source cannot name
        the hidden functions/locals. No heap closure, dynamic dispatch,
        mutable reference capture, recursion through the local name, or
        passing/returning closure values.
        """
        reserved=set(funcs)|set(self.templates)|set(self.record_templates)|set(self.enum_templates)|set(self.records)|set(self.enums)|set(SIGNATURES)|l._BUILTINS
        hidden={}
        counter=0
        def err(token,msg):
            raise l.TypeError(f"{token.location()}: {msg}")
        def expr(e,env):
            if e is None:
                return None
            if e.kind=="name" and env.get(e.value) is not None:
                err(e.token,"local closure may only be used as a direct call")
            children=tuple(expr(c,env) for c in e.children)
            if e.kind=="call" and env.get(e.value) is not None:
                target,aliases=env[e.value]
                return replace(e,value=target,children=tuple(l.Expr("name",e.token,a) for a in aliases)+children)
            return replace(e,children=children)
        def block(ss,outer,bindings=(),inside=False,active_task=None):
            nonlocal counter
            env=dict(outer)
            local=set(bindings)
            env.update((n,None) for n in bindings)
            out=[]
            for s in ss:
                if s.kind=="async_spawn":
                    # A legacy non-escaping closure is removed during
                    # lifting; preserve its original lexical collision
                    # check before the core checker sees the erased tree.
                    if s.value in env or s.value in reserved:
                        err(s.token,"task label collides with a visible name")
                    active_task=s.value
                elif s.kind=="async_join":
                    active_task=None
                if s.kind=="closure":
                    name,params,result,captures,first_class=s.value
                    if name==active_task:
                        err(s.token,"cannot shadow a live task handle")
                    if inside and not first_class:
                        err(s.token,"nested closure declarations are not supported")
                    if name in local or name in reserved:
                        err(s.token,"duplicate or reserved closure name")
                    counter+=1
                    if counter>MAX_CLOSURES or len(funcs)+counter>MAX_SPECIALIZED_FUNCTIONS:
                        err(s.token,"closure lifting limit exceeded")
                    target=PREFIX+"closure_"+str(counter)
                    aliases=[]
                    if first_class:
                        signature=fn_type(tuple(t for _,t in params),result)
                        self.fn_types.add(signature)
                        if len(self.fn_types)>MAX_FUNCTION_TYPES:err(s.token,"function type limit exceeded")
                        for n,t in captures:
                            if env.get(n) is not None:
                                err(s.token,"first-class closures cannot capture non-escaping closures")
                        lifted_params=tuple(captures)+tuple(params)
                        body=block(s.body,{},tuple(n for n,_ in lifted_params),True)
                        hidden[target]=l.Function(target,s.token,lifted_params,result,body)
                        # Assign a unique site ID independently from any nested declarations.
                        tag=int(target.rsplit("_",1)[-1])
                        self.closures[tag]=(signature,captures,target)
                        value=l.Expr("closure_value",s.token,tag,tuple(l.Expr("name",s.token,n) for n,_ in captures))
                        out.append(l.Stmt("let",s.token,(name,signature),value))
                        local.add(name);env[name]=None
                        continue
                    for i,(n,t) in enumerate(captures):
                        if env.get(n) is not None:
                            err(s.token,"closures cannot capture other local closures")
                        leaf=t
                        depth=0
                        while l._inner(leaf) is not None:
                            leaf=l._inner(leaf)
                            depth+=1
                        if leaf not in SCALARS or depth>16:
                            err(s.token,"closure captures must be immutable scalar or scalar-list snapshots")
                        alias=PREFIX+"capture_"+str(counter)+"_"+str(i)
                        aliases.append(alias)
                        out.append(l.Stmt("let",s.token,(alias,t),l.Expr("name",s.token,n)))
                    # Only explicitly named captures, ordinary params and
                    # global functions are visible in the lifted body; the
                    # checker rejects all other outer-variable references.
                    lifted_params=tuple(captures)+tuple(params)
                    body=block(s.body,{},tuple(n for n,_ in lifted_params),True)
                    hidden[target]=l.Function(target,s.token,lifted_params,result,body)
                    local.add(name)
                    env[name]=(target,tuple(aliases))
                    continue
                if s.kind=="assign" and env.get(s.value) is not None:
                    err(s.token,"cannot assign to a local closure")
                e=expr(s.expr,env)
                val=s.value
                if s.kind=="match":
                    val=tuple((enum,tag,b,block(body,env,(b,) if b else (),inside,active_task),tok)
                              for enum,tag,b,body,tok in val)
                body=block(s.body,env,(s.value,) if s.kind=="for" else (),inside,active_task)
                alt=block(s.alternate,env,(s.value,) if s.kind=="try" else (),inside,active_task)
                if s.kind in ("let","var","async_scope","async_join"):
                    n=val if s.kind in ("async_scope","async_join") else val[0]
                    if n in local:
                        err(s.token,f"duplicate declaration {n}")
                    local.add(n)
                    env[n]=None
                out.append(replace(s,value=val,expr=e,body=body,alternate=alt))
            return tuple(out)
        out={name:replace(fn,body=block(fn.body,{},tuple(n for n,_ in fn.params))) for name,fn in funcs.items()}
        out.update(hidden)
        return out

    def statement(self):
        # The explicit Fn annotation opts into first-class closures. Legacy
        # unannotated declarations retain direct-call scalar-list snapshots.
        if self.cur.kind in ("let","var") and self.tokens[self.i+1].kind=="id":
            saved=self.i
            token=self.cur;self.i+=2
            name=self.tokens[saved+1].value
            annotation=self.type_name() if self.accept(":") else None
            self.need("=")
            if self.accept("fn"):
                if token.kind!="let":
                    raise l.ParseError(f"{token.location()}: local closure must be immutable")
                def typed_names(limit):
                    self.need("(")
                    result=[]
                    if self.cur.kind!=")":
                        while True:
                            if len(result)>=limit:
                                raise l.ParseError("closure parameter/capture limit exceeded")
                            n=self.need("id").value
                            self.need(":")
                            result.append((n,self.type_name()))
                            if not self.accept(","):
                                break
                    self.need(")")
                    return tuple(result)
                params=typed_names(MAX_CLOSURE_PARAMETERS)
                self.need("->")
                result=self.type_name()
                if annotation and annotation!=fn_type(tuple(t for _,t in params),result):
                    raise l.ParseError("closure annotation does not match signature")
                cap=self.need("id")
                if cap.value!="capture":
                    raise l.ParseError(f"{cap.location()}: closure requires explicit capture(...)")
                captures=typed_names(MAX_CAPTURES)
                names=[n for n,_ in captures+params]
                if len(names)!=len(set(names)) or name in names:
                    raise l.ParseError("duplicate closure parameter or capture")
                self.closure_names.add(name)
                return l.Stmt("closure",token,(name,params,result,captures,annotation is not None),body=self.block())
            self.i=saved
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
            qualifier=tag.value
            if tag.value in self.enum_templates and self.cur.kind=="[":
                self.i-=1
                qualifier=self.type_name()
                if self.cur.kind!=".":raise l.ParseError("generic enum match requires variant qualifier")
            if self.accept("."):
                variant = self.need("id").value
                binder=None
                if self.accept("("):
                    binder=self.need("id").value
                    self.need(")")
                case = (qualifier,variant,binder)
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
    def __init__(self, funcs, natives, records, enums, enum_payloads, fn_types=(), closures=None, map_types=None, option_types=None):
        super().__init__(funcs,natives)
        self.records, self.enums = records,enums
        self.enum_payloads=enum_payloads
        self.fn_types=set(fn_types)
        self.closures=closures or {}
        self.dynamic_calls={}
        self.maps={**ORDERED_MAP_TYPES,**(map_types or {})}
        self.map_names={p:n for n,p in self.maps.items()}
        self.options={**OPTION_TYPES,**(option_types or {})}
        self.option_names={t:n for n,t in self.options.items()}
        self.payload_enums={enum for (enum,_),payload in enum_payloads.items() if payload is not None}
        self.nominal = set(records) | set(enums) | SPECIAL | set(RESULT_TYPES) | set(self.options)|set(self.maps)|ORDERED_TYPES | self.fn_types
        self.allowed_propagate=None
        self.cache = {}
        self.calls = set()
        self.singleton_depth = 0
        reserved = {"T","U"} | set(self.types) | set(funcs) | set(natives) | set(SIGNATURES) | BUILTIN_TYPES | l._BUILTINS
        for name in (*records,*enums):
            if name in reserved:
                raise l.TypeError(f"structured type {name} is reserved or conflicts with a function")
        for name in set(funcs)|set(natives):
            if name in SIGNATURES:
                raise l.TypeError(f"reserved structured operation {name}")
        self.types.update(self.nominal)
        # Record layouts form an acyclic graph. Validate even unused declarations.
        def depth(typ,active):
            if typ in SCALARS or (typ in enums and typ not in self.payload_enums):return 0
            if typ in ORDERED_SET_TYPES:return 1
            if typ in self.maps:
                if typ in active:raise l.TypeError("recursive collection layout is prohibited")
                return 1+depth(self.maps[typ][1],active|{typ})
            if typ in self.options:
                if typ in active:raise l.TypeError("recursive option layout is prohibited")
                return 1+depth(self.options[typ],active|{typ})
            if typ in self.fn_types:return 1
            if typ not in records:
                raise l.TypeError(f"unsupported record or enum field type {typ}")
            if typ in active:
                raise l.TypeError("recursive record layout is prohibited")
            d=1+max(depth(t,active|{typ}) for _,t in records[typ])
            if d>16:raise l.TypeError("record nesting exceeds limit")
            return d
        # Parsed nominal parameters are checked even when unused.
        for typ,value in (*self.maps.items(),*self.options.items()):
            v=value[1] if typ in self.maps else value
            if v not in SCALARS and v not in records and v not in self.fn_types and v not in self.maps and v not in self.options and v not in ORDERED_SET_TYPES:
                raise l.TypeError(f"unsupported structured collection value {v}")
        for r in records:
            if funcs:
                for _,t in records[r]:self.valid_type(t,next(iter(funcs.values())).token)
            depth(r,set())
        for (_, _),payload in enum_payloads.items():
            if payload is not None and depth(payload,set())>=16:
                raise l.TypeError("enum payload exceeds record nesting limit")

    def record_backed(self,t):
        return t in self.records or t in self.fn_types or t in self.maps or t in self.options or t in ORDERED_SET_TYPES

    def map_name(self,k,v):
        if (k,v) not in self.map_names:
            if len(self.maps)+len(self.options)>=MAX_STRUCTURED_TYPES:raise l.TypeError("structured collection type limit exceeded")
            name=f"SortedMap[{k},{v}]"
            self.maps[name]=(k,v);self.map_names[k,v]=name
            self.nominal.add(name);self.types.add(name)
        return self.map_names[k,v]

    def option_name(self,v):
        if v not in self.option_names:
            if not self.record_backed(v):return None
            if len(self.maps)+len(self.options)>=MAX_STRUCTURED_TYPES:raise l.TypeError("structured collection type limit exceeded")
            name=f"Option[{v}]"
            self.options[name]=v;self.option_names[v]=name
            self.nominal.add(name);self.types.add(name)
        return self.option_names[v]

    def valid_type(self,t,token):
        inner=t
        depth=0
        while l._inner(inner) is not None:
            inner=l._inner(inner)
            depth+=1
        if depth>16:
            self.err(token,"list nesting exceeds limit")
        # A function signature may contain structured/ordered values and Fn.
        # Validate leaves recursively; Unit allowed only as the return type.
        sig=fn_signature(inner)
        if sig:
            params,result=sig
            def supported(a):
                leaf=a
                while l._inner(leaf) is not None:leaf=l._inner(leaf)
                return leaf in SCALARS or leaf in self.nominal
            for p in params:
                if not supported(p):self.err(token,"function parameter requires scalar or structured value")
                self.valid_type(p,token)
            if result!="Unit" and not supported(result):self.err(token,"unsupported function result value")
            self.valid_type(result,token)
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
        if typ in self.options:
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
            builtin=typ in RESULT_TYPES or typ in self.options
            if typ in RESULT_TYPES:payload=RESULT_TYPES[typ][0 if tag=="Ok" else 1]
            elif typ in self.options:payload=self.options[typ] if tag=="Some" else None
            else:payload=self.enum_payloads.get((typ,tag))
            if (builtin and enum is not None) or (not builtin and enum!=typ) or (binder is None)!=(payload is None):
                self.err(token,"unknown, duplicate or wrong-type match case")
            if binder is not None and binder==self.async_handle:
                self.err(token,"cannot shadow a live task handle")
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
        if k=="closure_value":
            result,captures,_=self.closures[expr.value]
            for child,(_,typ) in zip(expr.children,captures):
                # Raw record values support scalar/opaque record captures, but
                # not arbitrary lists or legacy tuple/map/set representations.
                if typ not in SCALARS and typ not in self.records and typ not in self.fn_types and typ not in ORDERED_TYPES and typ not in self.maps and typ not in self.options:
                    self.err(t,"first-class captures require scalar or record-backed values")
                self.require(self.expression(child,typ),typ,child.token)
        elif k=="call" and any(expr.value in scope and fn_signature(scope[expr.value].type) for scope in reversed(self.scopes)):
            binding=self.lookup(expr.value,t)
            sig=fn_signature(binding.type)
            if sig is None:self.err(t,"shadowed function value is not callable")
            params,result=sig
            if len(expr.children)!=len(params):self.err(t,"function value argument count")
            for child,param in zip(expr.children,params):
                self.require(self.expression(child,param),param,child.token)
            self.dynamic_calls[id(expr)]=binding.type
        elif k=="field":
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
            elif supplied in self.options and self.result in self.options:
                result=self.options[supplied]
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
            wants=self.maps.get(expected,()) if is_map else ((ORDERED_SET_TYPES[expected],) if expected in ORDERED_SET_TYPES else ())
            ts=[]
            for i,child in enumerate(expr.children):
                want=f"List[{wants[i]}]" if wants else None
                supplied=self.expression(child,want)
                if want:self.require(supplied,want,child.token)
                scalar=l._inner(want if want else supplied)
                allowed=scalar in SCALARS or (is_map and i==1 and self.record_backed(scalar))
                if not allowed:self.err(t,"sorted keys require ordered scalar lists; map values may also be immutable records")
                ts.append(scalar)
            result=self.map_name(*ts) if is_map else ORDERED_SET_NAMES[ts[0]]
        elif k=="call" and expr.value in ("sortedMapFind","sortedMapContains","sortedSetContains"):
            if len(expr.children)!=2:self.err(t,"sorted collection lookup requires two arguments")
            collection=self.expression(expr.children[0])
            if expr.value=="sortedSetContains":
                if collection not in ORDERED_SET_TYPES:self.err(t,"expected SortedSet")
                key=ORDERED_SET_TYPES[collection]
            else:
                if collection not in self.maps:self.err(t,"expected SortedMap")
                key,value=self.maps[collection]
            self.require(self.expression(expr.children[1],key),key,expr.children[1].token)
            result=self.option_name(value) if expr.value=="sortedMapFind" else "Bool"
        elif k=="call" and expr.value in ("Some","None"):
            if expr.value=="Some":
                if len(expr.children)!=1:self.err(t,"Some requires one argument")
                want=self.options.get(expected)
                payload=self.expression(expr.children[0],want)
                if want:self.require(payload,want,expr.children[0].token)
                result=self.option_name(payload)
                if result is None:self.err(t,"Some requires a scalar or record-backed argument")
            else:
                if expr.children:self.err(t,"None requires no arguments")
                if expected not in self.options:self.err(t,"None requires an explicit Option type context")
                result=expected
        elif k=="call" and expr.value=="isSome":
            if len(expr.children)!=1 or self.expression(expr.children[0]) not in self.options:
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
    vs="Record" if value==RECORD_TYPE else value
    def less(a,b):
        return f"(!({a}) and ({b}))" if key=="Bool" else f"({a} < {b})"
    return f"""
fn __v8_sortedMapBuild_{suffix}(keys:List[{key}],vals:List[{value}],lo:Int,hi:Int)->RecordValue {{
    if lo>=hi {{return __v8_recPushInt(__v8_recEmpty(),0);}}
    var mid=lo;
    var remaining=hi-lo;
    while remaining>1 {{mid=mid+1;remaining=remaining-2;}}
    let a=__v8_recPush{key}(__v8_recPushInt(__v8_recEmpty(),1),keys[mid]);
    let b=__v8_recPush{vs}(a,vals[mid]);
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
        if k==found {{return __v8_recPush{vs}(__v8_recPushInt(__v8_recEmpty(),1),__v8_recGet{vs}(node,2));}}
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
        self.dispatch={t:PREFIX+"dispatch_"+str(i) for i,t in enumerate(sorted(checker.fn_types))}
        self.dynamic_types=set()
        for name,fn in checker.funcs.items():
            if self.typ(fn.result)!=fn.result or any(self.typ(t)!=t for _,t in fn.params):
                if name=="main":
                    raise l.TypeError("main may not expose a structured return")
                self.internal[name]=PREFIX+"internal_"+name
    def typ(self,t):
        inner=l._inner(t)
        if inner is not None:return "List["+self.typ(inner)+"]"
        if t in self.c.fn_types:return RECORD_TYPE
        if t in self.c.payload_enums or t in self.c.records or (t in RESULT_TYPES and t!=RESULT) or t in self.c.options or t in self.c.maps or t in ORDERED_TYPES:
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
        if k=="closure_value":
            _,captures,_=self.c.closures[e.value]
            return self.record(t,[(lit(t,e.value),"Int")]+[(self.expr(c),typ) for c,(_,typ) in zip(e.children,captures)])
        if id(e) in self.c.dynamic_calls:
            ft=self.c.dynamic_calls[id(e)]
            self.dynamic_types.add(ft)
            return l.Expr("call",t,self.dispatch[ft],(name(t,e.value),*(self.expr(c) for c in e.children)))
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
            else:key,value=self.c.maps[typ]
            value=self.typ(value)
            self.ordered_pairs.add((key,value))
            if e.value in ("sortedMap","sortedSet"):
                return replace(e,value=typ if typ in ORDERED_SET_TYPES else PREFIX+"sortedMap_"+key+"_"+value,children=args)
            found=replace(e,value=PREFIX+"sortedMapFind_"+key+"_"+value,children=args)
            if e.value=="sortedMapFind":return found
            return binop(t,"==",self.core_field(t,found,0,"Int"),lit(t,1))
        if k=="call" and e.value in ("Some","None"):
            typ=self.c.cache[id(e)]
            fields=[(lit(t,1 if e.value=="Some" else 0),"Int")]
            if e.value=="Some":fields.append((self.expr(e.children[0]),self.c.options[typ]))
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
                    else:payload_type=self.c.options[rtype]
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
                elif typ in self.c.options:payload_type=self.c.options[typ]
                else:payload_type=self.c.enum_payloads[typ,tag]
                b=(l.Stmt("let",token,(binder,self.typ(payload_type)),self.payload(token,tmp,typ,payload_type)),)+b
            tagnum=(1 if tag in ("Ok","Some") else 0) if typ in RESULT_TYPES or typ in self.c.options else variants.index(tag)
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
        for signature in sorted(self.dynamic_types):
            params,result=fn_signature(signature)
            # Build checked dispatch as ordinary core code. Reject an invalid
            # site tag explicitly by trapping via a compiler-private primitive.
            tok=next(iter(funcs.values())).token
            rc="__v8_callable"
            args=tuple(("__v8_arg_"+str(i),self.typ(t)) for i,t in enumerate(params))
            body=[]
            for tag,(sig,captures,target) in sorted(self.c.closures.items()):
                if sig!=signature:continue
                actual=tuple(self.core_field(tok,name(tok,rc),i+1,t) for i,(_,t) in enumerate(captures))+tuple(name(tok,n) for n,_ in args)
                cond=binop(tok,"==",self.core_field(tok,name(tok,rc),0,"Int"),lit(tok,tag))
                call=l.Expr("call",tok,self.internal.get(target,target),actual)
                body.append(l.Stmt("if",tok,expr=cond,body=(l.Stmt("return",tok,expr=call),)))
            # A malformed dispatch target is unreachable from checked source;
            # a hostile raw VBC must still trap instead of falling through.
            # The default call always throws, but the following typed return
            # is required by the core definite-return checker.
            body.append(l.Stmt("expr",tok,expr=l.Expr("call",tok,PREFIX+"collectionFail",(lit(tok,0),))))
            if result=="Unit":fallback=None
            elif self.typ(result)==RECORD_TYPE:fallback=l.Expr("call",tok,PREFIX+"recEmpty")
            elif self.typ(result) in SCALARS:fallback=lit(tok,{"Int":0,"Float":0.0,"Bool":False,"String":""}[self.typ(result)])
            elif l._inner(self.typ(result)) is not None:fallback=l.Expr("list",tok,children=())
            else:raise l.TypeError("unsupported function value result type")
            body.append(l.Stmt("return",tok,expr=fallback))
            n=self.dispatch[signature]
            out[n]=l.Function(n,tok,((rc,RECORD_TYPE),)+args,self.typ(result),tuple(body))
        return out

def check_structured(source,natives):
    parser=Parser(source)
    funcs=parser.parse()
    if set(parser.templates)&set(natives):
        raise l.TypeError("generic function conflicts with native capability")
    if parser.closure_names&set(natives):
        raise l.TypeError("local closure conflicts with native capability")
    checker=Checker(funcs,natives,parser.records,parser.enums,parser.enum_payloads,parser.fn_types,parser.closures,parser.structured_map_types,parser.structured_option_types)
    checker.validate()
    # Run the existing verifier/checker on the erased IR AST, preserving the
    # original frontend restrictions and independently validating all helpers.
    erased=Eraser(checker).lower(funcs)
    l.Checker(erased,natives).validate()
    return erased
