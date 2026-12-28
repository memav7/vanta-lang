"""Vanta 0.1 lexer, parser, static checker and bounded tree-walking interpreter.

The host may explicitly register trusted native capabilities. The language itself
cannot import Python, perform arbitrary I/O, or reflect on opaque values.
"""
from __future__ import annotations

import json
import math
import re
import sys
from dataclasses import dataclass
from typing import Any, Callable, Mapping, TextIO

MAX_SOURCE = 1_000_000
MAX_VALUE = 1_000_000
MAX_ITEMS = 100_000
MAX_CALL_DEPTH = 128
INT_MIN = -(1 << 63)
INT_MAX = (1 << 63) - 1


class VantaError(Exception):
    """Base class for diagnostics."""


class ParseError(VantaError):
    pass


class TypeError(VantaError):
    pass


class RuntimeError(VantaError):
    pass


@dataclass(frozen=True)
class Token:
    kind: str
    value: str
    line: int
    col: int

    def location(self) -> str:
        return f"{self.line}:{self.col}"


@dataclass(frozen=True)
class Expr:
    kind: str
    token: Token
    value: Any = None
    children: tuple["Expr", ...] = ()


@dataclass(frozen=True)
class Stmt:
    kind: str
    token: Token
    value: Any = None
    expr: Expr | None = None
    body: tuple["Stmt", ...] = ()
    alternate: tuple["Stmt", ...] = ()


@dataclass(frozen=True)
class Function:
    name: str
    token: Token
    params: tuple[tuple[str, str], ...]
    result: str
    body: tuple[Stmt, ...]


@dataclass(frozen=True)
class Native:
    """A trusted host callable; call receives positional arguments.

    Types are primitive names or explicit List[T] or opaque capability names.
    The host must not register operations that violate its security policy.
    """
    params: tuple[str, ...]
    result: str
    call: Callable[..., Any]


@dataclass(frozen=True, repr=False)
class UntrustedString:
    value: str

    def __repr__(self) -> str:
        return "<UntrustedString redacted>"

    __str__ = __repr__


_TOKEN = re.compile(
    r'(?P<skip>[ \t\r\n]+)|(?P<comment>//[^\n]*|\#[^\n]*)|'
    r'(?P<string>"(?:[^"\\\x00-\x1f]|\\["\\/bfnrt]|\\u[0-9a-fA-F]{4})*")|'
    r'(?P<number>(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)|'
    r'(?P<id>[A-Za-z_][A-Za-z0-9_]*)|'
    r'(?P<op>->|==|!=|<=|>=|&&|\|\||[{}()\[\]:;,.=+*/%!?<>-])'
)

_KEYWORDS = {"fn", "let", "var", "return", "if", "else", "while", "for", "in",
             "true", "false", "and", "or", "not", "async", "await", "spawn", "record", "struct", "enum", "match", "try", "catch", "finally", "throw"}


def lex(source: str) -> list[Token]:
    if not isinstance(source, str) or len(source) > MAX_SOURCE:
        raise ParseError(f"source exceeds {MAX_SOURCE} characters or is not text")
    result: list[Token] = []
    offset, line, col = 0, 1, 1
    while offset < len(source):
        match = _TOKEN.match(source, offset)
        if match is None:
            raise ParseError(f"{line}:{col}: unexpected character {source[offset]!r}")
        kind, raw = match.lastgroup, match.group()
        if kind not in ("skip", "comment"):
            assert kind is not None
            if kind == "op" or kind == "id" and raw in _KEYWORDS:
                kind = raw
            result.append(Token(kind, raw, line, col))
            if len(result) > 100_000:
                raise ParseError("token limit exceeded")
        count = raw.count("\n")
        if count:
            line += count
            col = len(raw.rsplit("\n", 1)[1]) + 1
        else:
            col += len(raw)
        offset = match.end()
    result.append(Token("EOF", "", line, col))
    return result


class Parser:
    def __init__(self, source: str):
        self.tokens = lex(source)
        self.i = 0

    @property
    def cur(self) -> Token:
        return self.tokens[self.i]

    def accept(self, kind: str) -> Token | None:
        if self.cur.kind != kind:
            return None
        token = self.cur
        self.i += 1
        return token

    def need(self, kind: str) -> Token:
        token = self.accept(kind)
        if token is None:
            raise ParseError(f"{self.cur.location()}: expected {kind}, got {self.cur.kind}")
        return token

    def type_name(self) -> str:
        token = self.need("id")
        name = token.value
        if self.accept("[") or self.accept("<"):
            opener = self.tokens[self.i - 1].kind
            if name != "List":
                raise ParseError(f"{token.location()}: only List has a type parameter")
            name = f"List[{self.type_name()}]"
            self.need("]" if opener == "[" else ">")
        return name

    def parse(self) -> dict[str, Function]:
        funcs: dict[str, Function] = {}
        while self.cur.kind != "EOF":
            self.need("fn")
            name = self.need("id")
            self.need("(")
            params: list[tuple[str, str]] = []
            if self.cur.kind != ")":
                while True:
                    param = self.need("id")
                    self.need(":")
                    params.append((param.value, self.type_name()))
                    if not self.accept(","):
                        break
            self.need(")")
            result = self.type_name() if self.accept("->") else "Unit"
            if name.value in funcs:
                raise ParseError(f"{name.location()}: duplicate function {name.value}")
            funcs[name.value] = Function(name.value, name, tuple(params), result, self.block())
        return funcs

    def block(self) -> tuple[Stmt, ...]:
        self.need("{")
        statements: list[Stmt] = []
        pending: Token | None = None
        while self.cur.kind != "}":
            token = self.cur
            if token.kind == "EOF":
                raise ParseError(f"{token.location()}: missing closing brace")
            # Named task handles are lexical barriers, not ordinary values.
            # Enforce a single matching launch/join at direct sibling points
            # of this source block, before any structural lowering.
            if self.accept("spawn"):
                if pending is not None:
                    raise ParseError(f"{token.location()}: a task is already live in this block")
                handle = self.need("id")
                self.need("=")
                callee = self.need("id")
                self.need("(")
                inputs = self.expression()
                self.need(")")
                self.need(";")
                pending = handle
                statements.append(Stmt("async_spawn",token,handle.value,
                    Expr("async_map",token,callee.value,(inputs,))))
                continue
            if (token.kind == "let" and self.i+4 < len(self.tokens)
                    and tuple(t.kind for t in self.tokens[self.i+1:self.i+5]) == ("id","=","await","id")):
                self.i += 1
                result = self.need("id")
                self.need("=")
                self.need("await")
                handle = self.need("id")
                self.need(";")
                if pending is None or pending.value != handle.value:
                    raise ParseError(f"{handle.location()}: await requires the live task in this block")
                pending = None
                statements.append(Stmt("async_join",token,result.value))
                continue
            statements.append(self.statement())
            self.accept(";")
        if pending is not None:
            raise ParseError(f"{pending.location()}: task must be awaited in its launch block")
        self.need("}")
        return tuple(statements)

    def statement(self) -> Stmt:
        token = self.cur
        if token.kind in ("let", "var"):
            self.i += 1
            name = self.need("id")
            annotation = self.type_name() if self.accept(":") else None
            self.need("=")
            return Stmt(token.kind, token, (name.value, annotation), self.expression())
        if self.accept("async"):
            name = self.need("id")
            self.need("=")
            callee = self.need("id")
            self.need("(")
            values = self.expression()
            self.need(")")
            return Stmt("async_scope", token, name.value,
                        Expr("async_map", token, callee.value, (values,)), self.block())
        if self.accept("throw"):
            return Stmt("throw", token, expr=self.expression())
        if self.accept("try"):
            body = self.block()
            if self.accept("catch"):
                self.need("(")
                name = self.need("id")
                self.need(":")
                typ = self.type_name()
                if typ != "Int":
                    raise ParseError(f"{name.location()}: catch requires Int")
                self.need(")")
                body = (Stmt("try", token, name.value, body=body, alternate=self.block()),)
                if self.accept("finally"):
                    return Stmt("finally", token, body=body, alternate=self.block())
                return body[0]
            self.need("finally")
            return Stmt("finally", token, body=body, alternate=self.block())
        if self.accept("return"):
            if self.cur.kind in (";", "}"):
                return Stmt("return", token)
            return Stmt("return", token, expr=self.expression())
        if self.accept("if"):
            cond = self.expression()
            body = self.block()
            alternate = ()
            if self.accept("else"):
                alternate = (self.statement(),) if self.cur.kind == "if" else self.block()
            return Stmt("if", token, expr=cond, body=body, alternate=alternate)
        if self.accept("while"):
            return Stmt("while", token, expr=self.expression(), body=self.block())
        if self.accept("for"):
            name = self.need("id")
            self.need("in")
            return Stmt("for", token, name.value, self.expression(), self.block())
        if token.kind == "id" and self.tokens[self.i + 1].kind == "=":
            self.i += 2
            return Stmt("assign", token, token.value, self.expression())
        return Stmt("expr", token, expr=self.expression())

    _prec = {"||": 1, "or": 1, "&&": 2, "and": 2,
             "==": 3, "!=": 3, "<": 4, "<=": 4, ">": 4, ">=": 4,
             "+": 5, "-": 5, "*": 6, "/": 6, "%": 6}

    def expression(self, minimum: int = 0) -> Expr:
        token = self.cur
        if self.accept("await"):
            self.need("async")
            callee = self.need("id")
            self.need("(")
            values = self.expression()
            self.need(")")
            expr = Expr("async_map", token, callee.value, (values,))
        elif token.kind in ("!", "not", "-"):
            self.i += 1
            if token.kind == "-" and self.cur.kind == "number" and self.cur.value == str(1 << 63):
                self.i += 1
                expr = Expr("literal", token, INT_MIN)
            else:
                expr = Expr("unary", token, token.value, (self.expression(7),))
        elif self.accept("("):
            expr = self.expression()
            if self.accept(","):
                expr = Expr("tuple", token, children=(expr, self.expression()))
            self.need(")")
        elif self.accept("["):
            values: list[Expr] = []
            if self.cur.kind != "]":
                while True:
                    values.append(self.expression())
                    if not self.accept(","):
                        break
                    if self.cur.kind == "]":
                        break
            self.need("]")
            expr = Expr("list", token, children=tuple(values))
        elif token.kind == "number":
            self.i += 1
            try:
                number = float(token.value) if any(c in token.value for c in ".eE") else int(token.value)
            except (ValueError, OverflowError):
                raise ParseError(f"{token.location()}: invalid number") from None
            if isinstance(number, int) and not INT_MIN <= number <= INT_MAX:
                raise ParseError(f"{token.location()}: Int literal out of range")
            if isinstance(number, float) and not math.isfinite(number):
                raise ParseError(f"{token.location()}: Float literal must be finite")
            expr = Expr("literal", token, number)
        elif self.accept("string"):
            value = json.loads(token.value)
            try:
                value.encode("utf-8")
            except UnicodeEncodeError:
                raise ParseError(f"{token.location()}: invalid Unicode string") from None
            expr = Expr("literal", token, value)
        elif self.accept("true") or self.accept("false"):
            expr = Expr("literal", token, token.kind == "true")
        elif self.accept("id"):
            # Generic instantiation may contain nested type applications;
            # indexing is distinguished by an invocation after the outer ']'.
            type_args = None
            qualified_enum = False
            if self.cur.kind == "[":
                j=self.i
                depth=0
                while j < len(self.tokens) and j-self.i<512:
                    kind=self.tokens[j].kind
                    if kind=="[":depth+=1
                    elif kind=="]":
                        depth-=1
                        if depth==0:break
                    j+=1
                qualified_enum=(j+1<len(self.tokens) and depth==0 and self.tokens[j].kind=="]"
                    and self.tokens[j+1].kind=="." and token.value in getattr(self,"enum_templates",{}))
                if (j+1<len(self.tokens) and depth==0 and self.tokens[j].kind=="]"
                        and (self.tokens[j+1].kind=="(" or qualified_enum)):
                    self.need("[")
                    args=[self.type_name()]
                    while self.accept(","):
                        if len(args)>=4:
                            raise ParseError(f"{token.location()}: at most four generic type arguments")
                        args.append(self.type_name())
                    self.need("]")
                    type_args=tuple(args)
            if self.accept("("):
                args: list[Expr] = []
                if self.cur.kind != ")":
                    while True:
                        args.append(self.expression())
                        if not self.accept(","):
                            break
                self.need(")")
                expr = Expr("generic_call", token, (token.value,type_args), tuple(args)) if type_args is not None else Expr("call", token, token.value, tuple(args))
            elif qualified_enum:
                expr=Expr("generic_enum",token,(token.value,type_args))
            else:
                expr = Expr("name", token, token.value)
        else:
            raise ParseError(f"{token.location()}: expected expression, got {token.kind}")
        while True:
            if self.accept("."):
                field = self.need("id")
                if self.accept("("):
                    args = []
                    if self.cur.kind != ")":
                        while True:
                            args.append(self.expression())
                            if not self.accept(","):
                                break
                    self.need(")")
                    expr = Expr("variant_call", field, field.value, (expr, *args))
                else:
                    expr = Expr("field", field, field.value, (expr,))
                continue
            if self.accept("?"):
                expr = Expr("propagate", token, children=(expr,))
                continue
            if self.cur.kind == "[":
                t = self.need("[")
                index = self.expression()
                self.need("]")
                expr = Expr("index", t, children=(expr, index))
                continue
            precedence = self._prec.get(self.cur.kind, -1)
            if precedence < minimum:
                return expr
            op = self.cur
            self.i += 1
            right = self.expression(precedence + 1)
            expr = Expr("binary", op, op.value, (expr, right))


def _inner(t: str) -> str | None:
    if t.startswith("List[") and t.endswith("]"):
        return t[5:-1]
    return None


_BASE = {"Int", "Float", "Bool", "String", "Unit", "UntrustedString"}
_BUILTINS = {"print", "len", "untrusted"}
_NUMERIC = {"Int", "Float"}

# This supplementary heuristic is intentionally narrow: a compiler cannot
# infer whether arbitrary text represents a credential. Diagnostics never
# echo matched literal contents. Secretless runtime capabilities remain the
# primary policy control.
_CREDENTIAL_NAMES = {
    "apikey", "password", "passwd", "secret", "clientsecret", "accesskey",
    "accesstoken", "refreshtoken", "authtoken", "privatekey", "dbpassword",
}
_CREDENTIAL_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"(?i)(?:^|\s)Bearer\s+[A-Za-z0-9._~+/=-]{8,}"),
)


def _credential_name(name: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]", "", name.lower())
    return normalized in _CREDENTIAL_NAMES


def _credential_literal(value: Any) -> bool:
    return type(value) is str and any(pattern.search(value) for pattern in _CREDENTIAL_PATTERNS)


def _primitive_type(value: Any) -> str:
    if type(value) is bool:
        return "Bool"
    if type(value) is int:
        return "Int"
    if type(value) is float:
        return "Float"
    if type(value) is str:
        return "String"
    if value is None:
        return "Unit"
    if isinstance(value, UntrustedString):
        return "UntrustedString"
    raise ValueError("not a primitive")


def _printable(t: str) -> bool:
    element = _inner(t)
    return _printable(element) if element is not None else t in {"Int", "Float", "Bool", "String", "Unit"}


def _compatible(actual: str, expected: str) -> bool:
    if actual == expected:
        return True
    if actual == "List[?]" and _inner(expected) is not None:
        return True
    return False


@dataclass
class Binding:
    type: str
    mutable: bool


class Checker:
    def __init__(self, funcs: dict[str, Function], natives: Mapping[str, Native]):
        self.funcs = funcs
        self.natives = natives
        self.types = set(_BASE)
        self.scopes: list[dict[str, Binding]] = []
        self.result = "Unit"
        self.async_active = False
        self.async_handle: str | None = None
        for name, native in natives.items():
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) or name in _KEYWORDS | _BUILTINS:
                raise TypeError(f"invalid or reserved native name {name!r}")
            if not isinstance(native, Native) or not callable(native.call):
                raise TypeError(f"invalid native registration {name!r}")
            for t in (*native.params, native.result):
                while _inner(t) is not None:
                    t = _inner(t)
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", t):
                    raise TypeError("invalid native type")
                self.types.add(t)

    def err(self, token: Token, msg: str):
        raise TypeError(f"{token.location()}: {msg}")

    def valid_type(self, t: str, token: Token):
        element = _inner(t)
        if element is not None:
            self.valid_type(element, token)
        elif t not in self.types:
            self.err(token, f"unknown type {t}")

    def lookup(self, name: str, token: Token) -> Binding:
        if name == self.async_handle:
            self.err(token,"task handle is not a first-class value")
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        self.err(token, f"unknown variable {name}")

    def bind(self, name: str, typ: str, mutable: bool, token: Token):
        if name == self.async_handle:
            self.err(token,"cannot shadow a live task handle")
        if name in self.scopes[-1]:
            self.err(token, f"duplicate declaration {name}")
        self.scopes[-1][name] = Binding(typ, mutable)

    def require(self, actual: str, expected: str, token: Token):
        if not _compatible(actual, expected):
            self.err(token, f"expected {expected}, received {actual}")

    def validate(self):
        if "main" not in self.funcs:
            raise TypeError("program must declare fn main()")
        if self.funcs["main"].params:
            self.err(self.funcs["main"].token, "main must not take parameters")
        for fn in self.funcs.values():
            if fn.name in _BUILTINS or fn.name in self.natives:
                self.err(fn.token, f"function name {fn.name} is reserved")
            self.valid_type(fn.result, fn.token)
            seen = set()
            for n, t in fn.params:
                if n in seen:
                    self.err(fn.token, f"duplicate parameter {n}")
                seen.add(n)
                self.valid_type(t, fn.token)
        for fn in self.funcs.values():
            self.result = fn.result
            self.async_active = False
            self.async_handle = None
            self.scopes = [{n: Binding(t, False) for n, t in fn.params}]
            returns = self.block(fn.body, scoped=False)
            if fn.result != "Unit" and not returns:
                self.err(fn.token, f"function {fn.name} may exit without returning {fn.result}")

        self.validate_async_graph()

    def validate_async_graph(self):
        # Worker functions have no authority for I/O, host capabilities,
        # or nested dispatch. Traverse even unreachable source branches.
        def exprs(statements):
            pending = list(statements)
            while pending:
                node = pending.pop()
                if isinstance(node, Stmt):
                    pending.extend(node.body)
                    pending.extend(node.alternate)
                    if node.expr is not None:
                        pending.append(node.expr)
                elif isinstance(node, Expr):
                    yield node
                    pending.extend(node.children)

        targets = {e.value for fn in self.funcs.values()
                   for e in exprs(fn.body) if e.kind == "async_map"}
        seen = set()
        while targets:
            name = targets.pop()
            if name in seen:
                continue
            seen.add(name)
            fn = self.funcs[name]
            for expr in exprs(fn.body):
                if expr.kind == "async_map":
                    self.err(expr.token, "nested async work is prohibited")
                if expr.kind == "call":
                    if expr.value == "len":
                        continue
                    if expr.value not in self.funcs:
                        self.err(expr.token, "async worker must not call host capabilities or perform I/O")
                    targets.add(expr.value)

    def block(self, statements: tuple[Stmt, ...], scoped=True) -> bool:
        if scoped:
            self.scopes.append({})
        returns = False
        for stmt in statements:
            always = self.statement(stmt)
            returns = returns or always
        if scoped:
            self.scopes.pop()
        return returns

    def protected_block(self, statements, token):
        previous=getattr(self,"exception_depth",0)
        if previous>=32:
            self.err(token,"exception handler depth exceeds 32")
        self.exception_depth=previous+1
        try:
            return self.block(statements)
        finally:
            self.exception_depth=previous

    def statement(self, stmt: Stmt) -> bool:
        t = stmt.token
        if stmt.kind in ("let", "var"):
            name, annotation = stmt.value
            if _credential_name(name) and stmt.expr.kind == "literal" and type(stmt.expr.value) is str:
                self.err(t, "SEC-003: hardcoded credential declaration; use an approved credential capability")
            actual = self.expression(stmt.expr, annotation)
            if annotation is not None:
                self.valid_type(annotation, t)
                self.require(actual, annotation, t)
            elif actual == "List[?]":
                self.err(t, "empty list requires a type annotation")
            self.bind(name, annotation or actual, stmt.kind == "var", t)
        elif stmt.kind == "async_spawn":
            if self.async_active or getattr(self,"exception_depth",0):
                self.err(t,"nested async scopes or async inside protected blocks are prohibited")
            if any(stmt.value in scope for scope in self.scopes) or stmt.value in self.funcs or stmt.value in self.natives or stmt.value in _BUILTINS:
                self.err(t,"task label collides with a visible name")
            self.require(self.expression(stmt.expr),"List[Int]",t)
            self.async_active = True
            self.async_handle = stmt.value
        elif stmt.kind == "async_join":
            if not self.async_active or self.async_handle is None:
                self.err(t,"await requires a live task")
            self.async_active = False
            self.async_handle = None
            self.bind(stmt.value,"List[Int]",False,t)
        elif stmt.kind == "async_scope":
            # The bounded lexical continuation is always joined before its
            # immutable result becomes visible. No handle escapes the frame.
            if self.async_active or getattr(self, "exception_depth", 0):
                self.err(t, "nested async scopes or async inside protected blocks are prohibited")
            self.require(self.expression(stmt.expr), "List[Int]", t)
            self.async_active = True
            try:
                self.block(stmt.body)
            finally:
                self.async_active = False
            self.bind(stmt.value, "List[Int]", False, t)
        elif stmt.kind == "assign":
            binding = self.lookup(stmt.value, t)
            if _credential_name(stmt.value) and stmt.expr.kind == "literal" and type(stmt.expr.value) is str:
                self.err(t, "SEC-003: hardcoded credential assignment; use an approved credential capability")
            if not binding.mutable:
                self.err(t, f"cannot assign to immutable binding {stmt.value}")
            self.require(self.expression(stmt.expr, binding.type), binding.type, t)
        elif stmt.kind == "expr":
            self.expression(stmt.expr)
        elif stmt.kind == "throw":
            self.require(self.expression(stmt.expr), "Int", t)
            return True
        elif stmt.kind == "try":
            if self.async_active:
                self.err(t, "exception handlers within async scope are prohibited")
            body_returns=self.protected_block(stmt.body,t)
            self.scopes.append({stmt.value: Binding("Int", False)})
            try:
                catch_returns=self.block(stmt.alternate, scoped=False)
            finally:
                self.scopes.pop()
            return body_returns and catch_returns
        elif stmt.kind == "finally":
            if self.async_active:
                self.err(t, "exception handlers within async scope are prohibited")
            body_returns=self.protected_block(stmt.body,t)
            cleanup_returns=self.block(stmt.alternate)
            return body_returns or cleanup_returns
        elif stmt.kind == "return":
            if self.async_active:
                self.err(t, "return before async scope joins is prohibited")
            actual = self.expression(stmt.expr, self.result) if stmt.expr else "Unit"
            self.require(actual, self.result, t)
            return True
        elif stmt.kind in ("if", "while"):
            self.require(self.expression(stmt.expr), "Bool", t)
            a = self.block(stmt.body)
            b = self.block(stmt.alternate)
            return stmt.kind == "if" and a and b
        elif stmt.kind == "for":
            if stmt.value == self.async_handle:
                self.err(t,"cannot shadow a live task handle")
            actual = self.expression(stmt.expr)
            item = _inner(actual)
            if item in (None, "?"):
                self.err(t, "for requires a typed list")
            self.scopes.append({stmt.value: Binding(item, False)})
            self.block(stmt.body, scoped=False)
            self.scopes.pop()
        return False

    def expression(self, expr: Expr, expected: str | None = None) -> str:
        kind, t = expr.kind, expr.token
        if kind == "literal":
            if _credential_literal(expr.value):
                self.err(t, "SEC-003: possible hardcoded credential literal; use an approved credential capability")
            return _primitive_type(expr.value)
        if kind == "name":
            return self.lookup(expr.value, t).type
        if kind == "list":
            elt = _inner(expected) if expected else None
            if not expr.children:
                return f"List[{elt or '?'}]"
            first = self.expression(expr.children[0], elt)
            if elt:
                self.require(first, elt, t)
            else:
                elt = first
            if "?" in elt:
                self.err(t, "cannot infer nested empty list type")
            for e in expr.children[1:]:
                self.require(self.expression(e, elt), elt, e.token)
            return f"List[{elt}]"
        if kind == "async_map":
            if self.async_active:
                self.err(t, "nested async work is prohibited")
            fn = self.funcs.get(expr.value)
            if fn is None or tuple(t for _, t in fn.params) != ("Int",) or fn.result != "Int":
                self.err(t, "async target requires a guest Int -> Int function")
            self.require(self.expression(expr.children[0], "List[Int]"), "List[Int]", t)
            return "List[Int]"
        if kind == "index":
            container = self.expression(expr.children[0])
            inner = _inner(container)
            if inner in (None, "?"):
                self.err(t, "indexing requires a typed list")
            self.require(self.expression(expr.children[1]), "Int", t)
            return inner
        if kind == "unary":
            a = self.expression(expr.children[0])
            if expr.value in ("!", "not"):
                self.require(a, "Bool", t)
                return "Bool"
            if a not in _NUMERIC:
                self.err(t, "unary - requires a numeric value")
            return a
        if kind == "binary":
            a, b = (self.expression(child) for child in expr.children)
            op = expr.value
            if op in ("||", "or", "&&", "and"):
                self.require(a, "Bool", t)
                self.require(b, "Bool", t)
                return "Bool"
            if op in ("==", "!="):
                if not (_printable(a) and _printable(b) and (a == b or {a, b} == _NUMERIC)):
                    self.err(t, f"cannot compare {a} and {b}")
                return "Bool"
            if op == "+" and a == b == "String":
                return "String"
            if op in ("<", "<=", ">", ">=") and a == b == "String":
                return "Bool"
            if a not in _NUMERIC or b not in _NUMERIC:
                self.err(t, f"operator {op} does not accept {a} and {b}")
            if op in ("<", "<=", ">", ">="):
                return "Bool"
            if op == "%":
                self.require(a, "Int", t)
                self.require(b, "Int", t)
                return "Int"
            return "Float" if op == "/" or "Float" in (a, b) else "Int"
        if kind == "call":
            name = expr.value
            if name in _BUILTINS:
                if len(expr.children) != 1:
                    self.err(t, f"{name} expects exactly one argument")
                actual = self.expression(expr.children[0])
                if name == "print":
                    if not _printable(actual):
                        self.err(t, f"printing {actual} is prohibited; redact or validate through an approved capability")
                    return "Unit"
                if name == "len":
                    if actual != "String" and _inner(actual) is None:
                        self.err(t, f"len does not accept {actual}")
                    return "Int"
                self.require(actual, "String", t)
                return "UntrustedString"
            if name in self.funcs:
                fn = self.funcs[name]
                params, ret = tuple(p[1] for p in fn.params), fn.result
            elif name in self.natives:
                n = self.natives[name]
                params, ret = n.params, n.result
            else:
                self.err(t, f"unknown function {name}")
            if len(expr.children) != len(params):
                self.err(t, f"{name} expects {len(params)} arguments, received {len(expr.children)}")
            for child, param in zip(expr.children, params):
                self.require(self.expression(child, param), param, child.token)
            return ret
        self.err(t, "unexpected expression")


def _normalise(value: Any, expected: str) -> Any:
    """Validate trusted native result shape; language lists become tuples."""
    element = _inner(expected)
    if element is not None:
        if not isinstance(value, (tuple, list)) or len(value) > MAX_ITEMS:
            raise RuntimeError(f"native result does not satisfy {expected}")
        return tuple(_normalise(v, element) for v in value)
    if expected in _BASE:
        try:
            actual = _primitive_type(value)
        except ValueError:
            raise RuntimeError(f"native result does not satisfy {expected}") from None
        if actual != expected:
            raise RuntimeError(f"native result expected {expected}, received {actual}")
        if expected == "UntrustedString":
            _bounded(value.value)
        return _bounded(value)
    # Opaque capability values are controlled by host registration. The
    # interpreter does not inspect them, log them, or expose Python attributes.
    if value is None:
        raise RuntimeError(f"native result for opaque type {expected} was null")
    return value


def _bounded(value: Any) -> Any:
    if type(value) is int and not INT_MIN <= value <= INT_MAX:
        raise RuntimeError("integer overflow")
    if type(value) is float and not math.isfinite(value):
        raise RuntimeError("non-finite floating-point result")
    if type(value) is str:
        if len(value) > MAX_VALUE:
            raise RuntimeError("string length limit exceeded")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise RuntimeError("invalid Unicode string") from None
    if type(value) is tuple and len(value) > MAX_ITEMS:
        raise RuntimeError("collection length limit exceeded")
    return value


def _display(value: Any) -> str:
    if value is None:
        return "unit"
    if type(value) is bool:
        return "true" if value else "false"
    if type(value) is tuple:
        result = "[" + ", ".join(_display(item) for item in value) + "]"
        return _bounded(result)
    if type(value) in (str, int, float):
        return str(value)
    raise RuntimeError("cannot print opaque or untrusted value")


class _Returned(Exception):
    def __init__(self, value):
        self.value = value


class _GuestThrown(Exception):
    def __init__(self, code):
        self.code=code


class Interpreter:
    def __init__(self, funcs, natives, output, max_steps):
        self.funcs = funcs
        self.natives = natives
        self.output = output
        self.remaining = max_steps
        self.depth = 0
        self.scopes: list[dict[str, Any]] = []
        self.cancel = None

    def tick(self, token=None):
        if self.cancel is not None and self.cancel.is_set():
            raise RuntimeError("async task cancelled")
        self.remaining -= 1
        if self.remaining < 0:
            where = f"{token.location()}: " if token else ""
            raise RuntimeError(where + "execution step budget exceeded")

    def lookup(self, name: str):
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        raise RuntimeError("internal unresolved name")

    def call(self, name: str, args: list[Any]):
        self.tick()
        if name == "print":
            self.output.write(_display(args[0]) + "\n")
            return None
        if name == "len":
            return len(args[0])
        if name == "untrusted":
            return UntrustedString(args[0])
        if name in self.natives:
            native = self.natives[name]
            try:
                value = native.call(*args)
            except Exception as error:
                from .record_native import CoreDomainError
                if name.startswith("__v8_") and isinstance(error,CoreDomainError):
                    raise RuntimeError(str(error)) from None
                # Do not leak credential values or sensitive argument content
                # through host exception strings.
                raise RuntimeError(f"native capability {name} failed") from None
            return _normalise(value, native.result)
        fn = self.funcs[name]
        if self.depth >= MAX_CALL_DEPTH:
            raise RuntimeError("call depth limit exceeded")
        self.depth += 1
        caller = self.scopes
        self.scopes = [dict(zip((p[0] for p in fn.params), args))]
        try:
            self.block(fn.body, scoped=False)
            return None
        except _Returned as returned:
            return returned.value
        finally:
            self.scopes = caller
            self.depth -= 1

    def block(self, statements, scoped=True):
        if scoped:
            self.scopes.append({})
        batch = None
        try:
            for stmt in statements:
                if stmt.kind == "async_spawn":
                    self.tick(stmt.token)
                    self.tick(stmt.expr.token)
                    if batch is not None:
                        raise RuntimeError("task already live")
                    batch = self.start_async(stmt.expr)
                elif stmt.kind == "async_join":
                    self.tick(stmt.token)
                    if batch is None:
                        raise RuntimeError("await without live task")
                    self.scopes[-1][stmt.value] = self.join_async(batch)
                    batch = None
                else:
                    self.statement(stmt)
        finally:
            # Cancellation on all exits (including traps and child failures)
            # is synchronous; an admitted task cannot outlive this block.
            if batch is not None:
                batch.cancel()
            if scoped:
                self.scopes.pop()

    def statement(self, stmt: Stmt):
        self.tick(stmt.token)
        if stmt.kind in ("let", "var"):
            self.scopes[-1][stmt.value[0]] = self.expression(stmt.expr)
        elif stmt.kind == "async_scope":
            self.tick(stmt.expr.token)
            with self.start_async(stmt.expr) as batch:
                self.block(stmt.body)
                self.scopes[-1][stmt.value] = self.join_async(batch)
        elif stmt.kind == "assign":
            val = self.expression(stmt.expr)
            for scope in reversed(self.scopes):
                if stmt.value in scope:
                    scope[stmt.value] = val
                    break
        elif stmt.kind == "expr":
            self.expression(stmt.expr)
        elif stmt.kind == "throw":
            raise _GuestThrown(self.expression(stmt.expr))
        elif stmt.kind == "try":
            try:
                self.block(stmt.body)
            except _GuestThrown as caught:
                self.scopes.append({stmt.value: caught.code})
                try:
                    self.block(stmt.alternate, scoped=False)
                finally:
                    self.scopes.pop()
        elif stmt.kind == "finally":
            # Fatal traps never run guest cleanup; cleanup itself is metered.
            try:
                self.block(stmt.body)
            except (_GuestThrown, _Returned):
                self.block(stmt.alternate)
                raise
            else:
                self.block(stmt.alternate)
        elif stmt.kind == "return":
            raise _Returned(self.expression(stmt.expr) if stmt.expr else None)
        elif stmt.kind == "if":
            self.block(stmt.body if self.expression(stmt.expr) else stmt.alternate)
        elif stmt.kind == "while":
            while self.expression(stmt.expr):
                self.tick(stmt.token)
                self.block(stmt.body)
        elif stmt.kind == "for":
            for item in self.expression(stmt.expr):
                self.tick(stmt.token)
                self.scopes.append({stmt.value: item})
                try:
                    self.block(stmt.body, scoped=False)
                finally:
                    self.scopes.pop()

    def start_async(self, expr: Expr):
        from io import StringIO
        from .async_batch import Batch, AdmissionError
        items = self.expression(expr.children[0])
        if len(items) > 32:
            raise RuntimeError("async batch exceeds 32 jobs")
        share = self.remaining // (2 * len(items)) if items else 0
        if items and not share:
            raise RuntimeError("insufficient async execution budget")
        self.remaining -= share * len(items)
        depth = self.depth
        funcs = self.funcs
        target = expr.value

        def worker(item, cancelled):
            child = Interpreter(funcs, {}, StringIO(), share)
            child.depth = depth
            child.cancel = cancelled
            return child.call(target, [item])

        try:
            return Batch(items, worker)
        except AdmissionError as exc:
            raise RuntimeError(str(exc)) from None
        except Exception:
            raise RuntimeError("async scheduler admission failed") from None

    def join_async(self, batch):
        try:
            return batch.join()
        except Exception:
            raise RuntimeError("async task failed") from None

    def expression(self, expr: Expr):
        self.tick(expr.token)
        kind = expr.kind
        if kind == "literal":
            return expr.value
        if kind == "name":
            return self.lookup(expr.value)
        if kind == "list":
            return _bounded(tuple(self.expression(child) for child in expr.children))
        if kind == "index":
            items = self.expression(expr.children[0])
            index = self.expression(expr.children[1])
            if not 0 <= index < len(items):
                raise RuntimeError(f"{expr.token.location()}: list index out of bounds")
            return items[index]
        if kind == "async_map":
            with self.start_async(expr) as batch:
                return self.join_async(batch)
        if kind == "call":
            return self.call(expr.value, [self.expression(child) for child in expr.children])
        if kind == "unary":
            a = self.expression(expr.children[0])
            return not a if expr.value in ("!", "not") else _bounded(-a)
        if kind == "binary":
            op = expr.value
            a = self.expression(expr.children[0])
            if op in ("&&", "and"):
                return a and self.expression(expr.children[1])
            if op in ("||", "or"):
                return a or self.expression(expr.children[1])
            b = self.expression(expr.children[1])
            try:
                if op == "+":
                    if type(a) is str and len(a) + len(b) > MAX_VALUE:
                        raise RuntimeError("string length limit exceeded")
                    return _bounded(a + b)
                if op == "-": return _bounded(a - b)
                if op == "*": return _bounded(a * b)
                if op == "/": return _bounded(a / b)
                if op == "%": return _bounded(a % b)
                if op == "==": return a == b
                if op == "!=": return a != b
                if op == "<": return a < b
                if op == "<=": return a <= b
                if op == ">": return a > b
                if op == ">=": return a >= b
            except ZeroDivisionError:
                raise RuntimeError(f"{expr.token.location()}: division by zero") from None
            except OverflowError:
                raise RuntimeError(f"{expr.token.location()}: arithmetic overflow") from None
        raise RuntimeError("internal unhandled expression")


def check(source: str, natives: Mapping[str, Native] | None = None) -> dict[str, Function]:
    """Parse and statically validate source. Returns immutable AST nodes."""
    try:
        from .structured import check_structured
        from .record_native import natives as internal_natives
        return check_structured(source, {**(natives or {}), **internal_natives()})
    except RecursionError:
        raise ParseError("source nesting or expression depth exceeds compiler limit") from None


def run(source: str, natives: Mapping[str, Native] | None = None,
        output: TextIO | None = None, max_steps: int = 100_000) -> Any:
    """Check and execute fn main() with a bounded instruction count."""
    if type(max_steps) is not int or max_steps <= 0:
        raise RuntimeError("max_steps must be a positive integer")
    from .record_native import natives as internal_natives
    registrations = {**(natives or {}), **internal_natives()}
    funcs = check(source, registrations)
    try:
        return Interpreter(funcs, registrations, sys.stdout if output is None else output, max_steps).call("main", [])
    except _GuestThrown:
        raise RuntimeError("uncaught guest exception") from None
    except RecursionError:
        raise RuntimeError("execution nesting exceeds interpreter limit") from None
