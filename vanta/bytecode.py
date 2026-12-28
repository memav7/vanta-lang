"""Portable VBC 3 stack-machine compiler for the existing Vanta frontend.

The source is checked using the same parser/type checker as the tree-walking
interpreter. Compilation exposes only the fixed native calls implemented by the
standalone VM; arbitrary trusted Python host capabilities are AST-only.

VBC 3 is a deterministic, human-readable format. Instructions use positional
operands, branches target zero-based instruction positions, and strings are UTF-8
hexadecimal (a single hyphen denotes an empty string).
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from . import lang
from .record_native import signatures as record_signatures

HEADER = "VANTA-BC 3"
MAX_INSTRUCTIONS_PER_FUNCTION = 100_000
MAX_LOCALS_PER_FUNCTION = 4096
MAX_FUNCTIONS = 512
MAX_PARAMETERS = 256
MAX_STACK_ITEMS = 4096
LIST_LITERAL_CHUNK = 128
MAX_STRING_BYTES = 1_000_000
MAX_TOTAL_INSTRUCTIONS = 100_000
# Keep the size of a generated artifact in the VM loader's expected range.
MAX_BYTECODE_BYTES = 4 * 1024 * 1024

_NATIVE_TYPES: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("sortInts", ("List[Int]",), "List[Int]"),
    ("parallelSquares", ("List[Int]",), "List[Int]"),
    ("binarySearch", ("List[Int]", "Int"), "Int"),
    ("topInts", ("List[Int]", "Int"), "List[Int]"),
)

# The extended VVM retains VBC 2 syntax; these are additional fixed native
# call signatures. Programs which use them require a v0.6-capable VM.
_COMPACT_NATIVE_TYPES: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("sortedInts", ("List[Int]",), "SortedInts"),
    ("sortedSearch", ("SortedInts","Int"), "Int"),
    ("zstdCompress", ("Bytes","Int"), "Bytes"),
    ("zstdDecompress", ("Bytes","Int"), "Bytes"),
    ("bytesFromHex", ("String",), "Bytes"),
    ("bytesToHex", ("Bytes",), "String"),
    ("asciiEncode", ("String",), "Bytes"),
    ("asciiDecode", ("Bytes",), "String"),
    ("latin1Encode", ("String",), "Bytes"),
    ("latin1Decode", ("Bytes",), "String"),
    ("utf8Encode", ("String",), "Bytes"),
    ("utf8Decode", ("Bytes",), "String"),
    ("byteLength", ("Bytes",), "Int"),
    ("byteAt", ("Bytes", "Int"), "Int"),
    ("packInts", ("List[Int]",), "PackedInts"),
    ("packedCount", ("PackedInts",), "Int"),
    ("packedWidth", ("PackedInts",), "Int"),
    ("packedAt", ("PackedInts", "Int"), "Int"),
    ("packedToList", ("PackedInts",), "List[Int]"),
    ("packedSerialize", ("PackedInts",), "Bytes"),
    ("packedDeserialize", ("Bytes",), "PackedInts"),
    ("packedVectorSum", ("PackedInts",), "Int"),
    ("packedVectorSumSquares", ("PackedInts",), "Int"),
    ("packedVectorAdd", ("PackedInts","PackedInts"), "PackedInts"),
    ("packedDot", ("PackedInts","PackedInts"), "Int"),
    ("packedParallelDot", ("PackedInts","PackedInts"), "Int"),
    ("packedSumWhere", ("PackedInts","PackedInts","Int","Int"), "Int"),
    ("simdBackend", (), "String"),
    ("packedSum", ("PackedInts",), "Int"),
    ("packedSumSquares", ("PackedInts",), "Int"),
    ("gzipCompress", ("Bytes", "Int"), "Bytes"),
    ("gzipDecompress", ("Bytes", "Int"), "Bytes"),
    ("packPages", ("PackedInts", "Int", "Int", "Int"), "PagedPacked"),
    ("pagedCount", ("PagedPacked",), "Int"),
    ("pagedAt", ("PagedPacked", "Int"), "Int"),
)

_BINARY = {
    "+": "ADD", "-": "SUB", "*": "MUL", "/": "DIV", "%": "MOD",
    "==": "EQ", "!=": "NE", "<": "LT", "<=": "LE", ">": "GT", ">=": "GE",
}
_BUILTINS = {"len": "LEN", "print": "PRINT", "untrusted": "UNTRUST"}


class CompileError(lang.VantaError):
    """A source program cannot be lowered to the portable VM format."""


def _signature_only(*_args):
    raise CompileError("compiler native signatures are not executable")


def native_signatures(*, compact: bool = False) -> dict[str, lang.Native]:
    """Fresh signature-only registry; compact=True enables v0.6 data natives.

    The default preserves the original registry for tools targeting older VMs.
    """
    return {
        name: lang.Native(params, result, _signature_only)
        for name, params, result in (_NATIVE_TYPES + _COMPACT_NATIVE_TYPES + tuple((n,p,r) for n,(p,r) in record_signatures().items()) if compact else _NATIVE_TYPES)
    }


@dataclass
class _LowerFunction:
    function: lang.Function
    code: list[list[str]] = field(default_factory=list)
    locals: int = 0  # peak physical frame slots
    next_slot: int = 0  # current lexical live range high end
    scopes: list[dict[str, int]] = field(default_factory=list)
    handlers: list = field(default_factory=list)

    def __post_init__(self):
        if len(self.function.name) > 128:
            raise CompileError("function name length limit exceeded")
        if len(self.function.params) > MAX_PARAMETERS:
            raise CompileError("function parameter limit exceeded")
        for typ in (self.function.result, *(t for _, t in self.function.params)):
            if typ.count("List[") > 16:
                raise CompileError("function type nesting limit exceeded")
        self.scopes = [{}]
        for name, _ in self.function.params:
            self.scopes[0][name] = self.slot()

    def slot(self) -> int:
        if self.next_slot >= MAX_LOCALS_PER_FUNCTION:
            raise CompileError("function live local slot limit exceeded")
        result = self.next_slot
        self.next_slot += 1
        self.locals = max(self.locals, self.next_slot)
        return result

    def lookup(self, name: str) -> int:
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        raise CompileError("unresolved variable after source validation")

    def emit(self, op: str, *args: str | int) -> int:
        if len(self.code) >= MAX_INSTRUCTIONS_PER_FUNCTION:
            raise CompileError("function instruction limit exceeded")
        pc = len(self.code)
        self.code.append([op, *(str(arg) for arg in args)])
        return pc

    def branch(self, op: str) -> int:
        return self.emit(op, "-")

    def patch(self, branch: int, target: int | None = None):
        if target is None:
            target = len(self.code)
        self.code[branch][1] = str(target)

    def block(self, statements: tuple[lang.Stmt, ...], *, scoped=True):
        checkpoint = self.next_slot
        if scoped:
            self.scopes.append({})
        try:
            for statement in statements:
                self.statement(statement)
        finally:
            if scoped:
                self.scopes.pop()
                # No closures or references to local bindings escape the
                # lexical scope. A subsequent binding always STOREs before
                # LOAD, even if the verifier joins different slot types.
                self.next_slot = checkpoint

    def cleanup(self, handler):
        cleanup, lexical = handler
        if cleanup:
            prior = self.scopes
            self.scopes = [dict(scope) for scope in lexical]
            try:
                self.block(cleanup)
            finally:
                self.scopes = prior

    def statement(self, stmt: lang.Stmt):
        kind = stmt.kind
        if kind in ("let", "var"):
            name, _ = stmt.value
            # Evaluate before entering the binding into the scope: a shadowing
            # declaration may read an outer variable with the same name.
            self.expression(stmt.expr)
            slot = self.slot()
            self.scopes[-1][name] = slot
            self.emit("STORE", slot)
        elif kind == "async_spawn":
            self.expression(stmt.expr.children[0])
            self.emit("ASYNCBEGIN",stmt.expr.value)
        elif kind == "async_join":
            self.emit("ASYNCEND")
            slot = self.slot()
            self.scopes[-1][stmt.value] = slot
            self.emit("STORE",slot)
        elif kind == "async_scope":
            self.expression(stmt.expr.children[0])
            self.emit("ASYNCBEGIN", stmt.expr.value)
            self.block(stmt.body)
            self.emit("ASYNCEND")
            slot = self.slot()
            self.scopes[-1][stmt.value] = slot
            self.emit("STORE", slot)
        elif kind == "assign":
            self.expression(stmt.expr)
            self.emit("STORE", self.lookup(stmt.value))
        elif kind == "expr":
            self.expression(stmt.expr)
            self.emit("POP")
        elif kind == "return":
            if stmt.expr is None:
                self.emit("PUSHU")
            else:
                self.expression(stmt.expr)
            if self.handlers:
                # Evaluate the return once, before any cleanup. Keep its
                # slot reserved while cleanups run in their lexical scopes.
                checkpoint = self.next_slot
                saved = self.slot()
                self.emit("STORE", saved)
                prior = self.handlers
                try:
                    for i in range(len(prior)-1,-1,-1):
                        self.emit("ENDTRY")
                        self.handlers = prior[:i]
                        self.cleanup(prior[i])
                finally:
                    self.handlers = prior
                self.emit("LOAD", saved)
                self.next_slot = checkpoint
            self.emit("RET")
        elif kind == "throw":
            self.expression(stmt.expr)
            self.emit("THROW")
        elif kind in ("try", "finally"):
            start = self.branch("TRY")
            lexical = tuple(dict(scope) for scope in self.scopes)
            handler = (stmt.alternate if kind=="finally" else (), lexical)
            self.handlers.append(handler)
            try:
                self.block(stmt.body)
            finally:
                self.handlers.pop()
            self.emit("ENDTRY")
            if kind=="finally":
                self.cleanup(handler)
            skip = self.branch("JMP")
            self.patch(start)
            checkpoint = self.next_slot
            caught = self.slot()
            self.emit("STORE", caught)
            if kind=="try":
                self.scopes.append({stmt.value:caught})
                try:
                    self.block(stmt.alternate,scoped=False)
                finally:
                    self.scopes.pop()
            else:
                self.cleanup(handler)
                self.emit("LOAD", caught)
                self.emit("THROW")
            self.next_slot = checkpoint
            self.patch(skip)
        elif kind == "if":
            self.expression(stmt.expr)
            skip_true = self.branch("JF")
            self.block(stmt.body)
            if stmt.alternate:
                skip_false = self.branch("JMP")
                self.patch(skip_true)
                self.block(stmt.alternate)
                self.patch(skip_false)
            else:
                self.patch(skip_true)
        elif kind == "while":
            test = len(self.code)
            self.expression(stmt.expr)
            exit_loop = self.branch("JF")
            self.block(stmt.body)
            self.emit("JMP", test)
            self.patch(exit_loop)
        elif kind == "for":
            # Freeze the iteration source by evaluating it once. A later
            # assignment to the user's var cannot alter the iteration list.
            # The loop owns its three hidden slots until its backedge ends.
            checkpoint = self.next_slot
            self.expression(stmt.expr)
            collection_slot = self.slot()
            self.emit("STORE", collection_slot)
            index_slot = self.slot()
            self.emit("PUSHI", 0)
            self.emit("STORE", index_slot)
            item_slot = self.slot()

            test = len(self.code)
            self.emit("LOAD", index_slot)
            self.emit("LOAD", collection_slot)
            self.emit("LEN")
            self.emit("LT")
            exit_loop = self.branch("JF")

            self.emit("LOAD", collection_slot)
            self.emit("LOAD", index_slot)
            self.emit("INDEX")
            self.emit("STORE", item_slot)
            self.scopes.append({stmt.value: item_slot})
            try:
                self.block(stmt.body, scoped=False)
            finally:
                self.scopes.pop()

            self.emit("LOAD", index_slot)
            self.emit("PUSHI", 1)
            self.emit("ADD")
            self.emit("STORE", index_slot)
            self.emit("JMP", test)
            self.patch(exit_loop)
            self.next_slot = checkpoint
        else:
            raise CompileError(f"unsupported statement kind: {kind}")

    def expression(self, expr: lang.Expr | None):
        if expr is None:
            raise CompileError("missing validated expression")
        kind = expr.kind
        if kind == "literal":
            value = expr.value
            if type(value) is bool:
                self.emit("PUSHB", int(value))
            elif type(value) is int:
                self.emit("PUSHI", value)
            elif type(value) is float:
                # Python repr preserves the value round-trip as an IEEE double.
                self.emit("PUSHF", repr(value))
            elif type(value) is str:
                encoded = value.encode("utf-8")
                if len(encoded) > MAX_STRING_BYTES:
                    raise CompileError("UTF-8 String byte limit exceeded")
                self.emit("PUSHS", encoded.hex() or "-")
            else:
                raise CompileError("unsupported literal after source validation")
        elif kind == "name":
            self.emit("LOAD", self.lookup(expr.value))
        elif kind == "list":
            # Bound live operands independently of list length. The VM merges
            # immutable chunks in one allocation, preserving evaluation order.
            children = expr.children
            if len(children) <= LIST_LITERAL_CHUNK:
                for child in children:
                    self.expression(child)
                self.emit("LIST", len(children))
            else:
                for start in range(0, len(children), LIST_LITERAL_CHUNK):
                    chunk = children[start:start + LIST_LITERAL_CHUNK]
                    for child in chunk:
                        self.expression(child)
                    self.emit("LIST", len(chunk))
                self.emit("LISTFLAT", (len(children)+LIST_LITERAL_CHUNK-1)//LIST_LITERAL_CHUNK)
        elif kind == "index":
            self.expression(expr.children[0])
            self.expression(expr.children[1])
            self.emit("INDEX")
        elif kind == "async_map":
            self.expression(expr.children[0])
            self.emit("ASYNCMAP", expr.value)
        elif kind == "call":
            for child in expr.children:
                self.expression(child)
            if expr.value in _BUILTINS:
                self.emit(_BUILTINS[expr.value])
            else:
                self.emit("CALL", expr.value, len(expr.children))
        elif kind == "unary":
            self.expression(expr.children[0])
            self.emit("NEG" if expr.value == "-" else "NOT")
        elif kind == "binary":
            op = expr.value
            self.expression(expr.children[0])
            if op in ("&&", "and", "||", "or"):
                is_and = op in ("&&", "and")
                short_circuit = self.branch("JF" if is_and else "JT")
                self.expression(expr.children[1])
                end = self.branch("JMP")
                self.patch(short_circuit)
                self.emit("PUSHB", 0 if is_and else 1)
                self.patch(end)
            else:
                self.expression(expr.children[1])
                self.emit(_BINARY[op])
        else:
            raise CompileError(f"unsupported expression kind: {kind}")

    def lower(self) -> list[str]:
        self.block(self.function.body, scoped=False)
        # Unit functions may fall through naturally. Non-Unit source checking
        # has already ensured all reachable paths return; the sentinel remains
        # unreachable there, but also serves as a valid end-of-branch target.
        self.emit("PUSHU")
        self.emit("RET")

        self.check_stack()
        header = [
            "FUNC", self.function.name, str(len(self.function.params)),
            str(self.locals), self.function.result,
            *(typ for _, typ in self.function.params),
        ]
        return [" ".join(header), *(" ".join(row) for row in self.code), "END"]

    def check_stack(self):
        """Keep generated artifacts inside loader stack limits and catch lowering bugs.

        This compiler-side check does not replace independent VM verification.
        """
        depths = {0: 0}
        pending = deque([0])
        while pending:
            pc = pending.popleft()
            op, *args = self.code[pc]
            height = depths[pc]
            if op.startswith("PUSH") or op == "LOAD":
                pops, pushes = 0, 1
            elif op in ("STORE", "POP", "RET", "JF", "JT", "THROW", "ASYNCBEGIN"):
                pops, pushes = 1, 0
            elif op == "ASYNCEND":
                pops, pushes = 0, 1
            elif op in ("JMP","TRY","ENDTRY"):
                pops, pushes = 0, 0
            elif op in ("LIST", "LISTFLAT"):
                pops, pushes = int(args[0]), 1
            elif op == "CALL":
                pops, pushes = int(args[1]), 1
            elif op == "INDEX" or op in _BINARY.values():
                pops, pushes = 2, 1
            elif op == "DUP":
                pops, pushes = 1, 2
            else:
                pops, pushes = 1, 1
            if height < pops or (op == "RET" and height != 1):
                raise CompileError("internal inconsistent emitted operand stack")
            after = height - pops + pushes
            if after > MAX_STACK_ITEMS:
                raise CompileError("operand stack item limit exceeded")
            if op in ("RET","THROW"):
                successors = ()
            elif op == "JMP":
                successors = (int(args[0]),)
            elif op in ("JF", "JT","TRY"):
                successors = (pc + 1, int(args[0]))
            else:
                successors = (pc + 1,)
            for target in successors:
                target_height = 1 if op=="TRY" and target==int(args[0]) else after
                if not 0 <= target < len(self.code):
                    raise CompileError("internal invalid control-flow target")
                if target in depths:
                    if depths[target] != target_height:
                        raise CompileError("internal inconsistent stack height at branch join")
                else:
                    depths[target] = target_height
                    pending.append(target)


def compile_source(source: str) -> str:
    """Verify and lower a source program to complete portable VBC 3 text.

    Static source errors are reported by `lang.check`; no host callbacks or
    source execution are performed. A runtime loader must independently check
    the generated bytecode, especially if it originated from an external file.
    """
    functions = lang.check(source, native_signatures(compact=True))
    if len(functions) > MAX_FUNCTIONS:
        raise CompileError("program function limit exceeded")
    lines = [HEADER]
    total_instructions = 0
    try:
        for fn in functions.values():
            lower = _LowerFunction(fn)
            lowered = lower.lower()
            total_instructions += len(lower.code)
            if total_instructions > MAX_TOTAL_INSTRUCTIONS:
                raise CompileError("program instruction limit exceeded")
            lines.extend(lowered)
    except RecursionError:
        raise CompileError("source nesting exceeds lowering limit") from None
    lines.append("DONE")
    result = "\n".join(lines) + "\n"
    if len(result) > MAX_BYTECODE_BYTES:
        raise CompileError("bytecode size limit exceeded")
    return result
