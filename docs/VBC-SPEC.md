# VANTA-BC 2: portable textual bytecode (experimental)

Vanta v0.2 adds a separate bytecode path; the existing AST interpreter remains
available and is the reference behavior for supported language operations.

## Wire format

UTF-8/ASCII text, one instruction per line, with whitespace-separated tokens.
A program starts with `VANTA-BC 2`, contains one or more functions, and ends with
`DONE`. Each function begins:

    FUNC name argc locals result [param_type ...]
    ... instructions ...
    END

Types: Int (signed 64-bit), Float (finite IEEE double), Bool, String (UTF-8),
Unit, UntrustedString; immutable List[T] with bounded nesting. Function
signature carries argument and result types. Locals are indexed from 0;
the first argc slots hold arguments. Jumps are zero-based instruction indexes
within the current function.

Example:

    VANTA-BC 2
    FUNC main 0 0 Unit
    PUSHI 42
    PRINT
    RET
    END
    DONE

## Instruction set

| Instructions | Operand(s) | Stack effect |
|---|---|---|
| PUSHI, PUSHF, PUSHB | literal (0/1 for Bool) | +1 |
| PUSHS | UTF-8 hex, '-' for empty | +1 |
| PUSHU | none | +1 |
| LOAD | slot | +1 |
| STORE | slot | -1 |
| LIST | item count | -n+1 |
| LISTFLAT | chunk count | -n+1 |
| INDEX | none | -1 |
| LEN, NEG, NOT | none | 0 |
| ADD SUB MUL DIV MOD | none | -1 |
| EQ NE LT LE GT GE | none | -1 |
| JMP | target | 0 |
| JF JT | target | -1 |
| CALL | function name, argc | -argc+1 |
| RET | none | -1, terminates frame |
| PRINT | none | 0 (consumes value, produces Unit) |
| UNTRUST | none | 0 (String -> opaque UntrustedString) |
| POP | none | -1 |
| DUP | none | +1 |

Only the fixed native functions sortInts(List[Int]), binarySearch(List[Int], Int)
topInts(List[Int], Int) and parallelSquares(List[Int]) are callable beyond program-declared functions.
User source cannot define names reserved for those natives. No arbitrary FFI,
dynamic import, filesystem, network, or Python host calls are supported.

## Verifier and runtime boundaries

1. The source parser/checker enforces declarations, type constraints and source
   immutability (and selected credential-literal heuristics).
2. The independent native loader bounds and parses bytecode.
3. The structural verifier checks instruction schema, numeric literals, function
   signatures, branch targets and stack-height consistency throughout reachable
   control flow. It also checks instruction operands even when unreachable.
4. The VM does runtime tag checking of values, function arguments and return
   values, initialized local accesses, arithmetic and security-specific operations.
   A structurally valid artifact may still fail at runtime.
5. VM execution has instruction, call-depth, stack, list, string, output and
   approximate allocation limits. The wrapper additionally limits process elapsed
   time; a standalone VM must be separately constrained by the host OS.
6. Arbitrary bytecode is not authenticated by this format. Cryptographic artifact
   signing and deployment admission are separate future components. A bytecode
   file can bypass source-only rules such as immutable binding declarations and
   secret naming heuristics; it cannot access arbitrary native host objects.

This is a custom stack VM, not JVM bytecode, a JIT, LLVM AOT or a formal proof of
memory safety. Native C++ requires fuzzing, sanitizers, independent security
review and OS containment before untrusted production use.


## v0.6 compact native extension

VBC 2 syntax is unchanged. New native functions use the existing CALL opcode;
the verifier checks declared names and arities; runtime checks opaque tags,
typed function boundaries, checked operations, and resource policies. The
compiler's compact registry exposes the v0.5 APIs for Bytes, PackedInts and
PagedPacked (including gzip and strict encodings). These opaque values may
not be directly printed or compared, and cannot be constructed from arbitrary
bytecode constants. Older VVM versions cannot execute the added native calls.
Zstandard, grouped/columnar serialization and packedSumWhere are not yet VVM
natives. Existing source AST and AOT have the filtered sum and optionally
Zstandard; grouped aggregation and VCL1 serialization are host-only APIs.

## 1.0 release candidate extension

`LISTFLAT n` consumes n list chunks in stack order and produces a single immutable concatenated list. The aggregate list and allocation limits still apply. The source compiler emits bounded chunks for large literals so the verifier need not raise the operand-stack limit. Older VBC2 runtimes do not recognize this extension; deploy the matching compiler and VM. The verifier performs control-flow type and definite-assignment analysis in addition to its structural checks. Runtime checks remain authoritative for value-dependent validation and source nominal types are not a bytecode authentication mechanism.

## RC3 compatibility boundary: VANTA-BC 3

The RC3 source compiler emits `VANTA-BC 3` to mark the supported RC-era
instruction/native set, including LISTFLAT and structured record lowering.
The RC3 loader continues reading both legacy VBC2 (including RC1/RC2's
extensions) and VBC3 with identical verification and budget checks. Unknown
versions reject. Older VMs reject the new header; recompile or upgrade the
runtime deliberately. A version header is not artifact provenance.

## Guest structured async extension (post-1.0 development)

ASYNCMAP function_name consumes one List[Int] and produces one
List[Int] (net stack effect 0), joining immediately.

ASYNCBEGIN function_name consumes the sole operand (List[Int]) in
the calling frame, begins a batch, and leaves the frame operand stack empty
(net -1). A frame may have at most one live scope and cannot begin it with an
active exception handler. ASYNCEND requires an empty operand stack and
one live scope, joins the batch, clears the scope state and pushes the ordered
List[Int] (net +1). Scope state must agree across CFG joins. RET, TRY,
another ASYNCBEGIN, and ASYNCMAP are rejected while the frame has a live
scope. Uncaught THROW or fatal execution trap destroys the frame-owned
scope, cancels queued work, and joins active work. No handle is a guest
value, parameter, return value, or operand.

The compiler emits VBC3; runtimes without these opcodes reject the artifact.
Use the matching compiler and VM. The named target must be a declared guest
function with one Int parameter and Int result. Its transitive call graph,
including unreachable instructions, cannot contain PRINT, UNTRUST, ASYNCMAP,
ASYNCBEGIN, ASYNCEND or native CALL targets. The verifier checks these
constraints independently of source.

Runtime admission is limited to 32 jobs per batch and 128 outstanding guest
jobs across concurrent invocations, with at most four reusable guest workers.
Fuel, memory and live-stack budgets are partitioned; host cancellation and
deadlines cooperate with structured join. A child failure is a non-catchable
batch trap, not a guest THROW sent to the parent. No partial result escapes;
effects the independent parent continuation already performed are not rolled
back. See P0-GUEST-ASYNC.md for examples and remaining limitations.
