# Opt-in register interpreter integration

Register execution is now an explicit engine exposed by the native CLI and the
additive C embedding ABI v1 / Python SDK. It independently verifies all VBC
instructions, lowers the selected transitive call graph into immutable IR once,
and never silently falls back to the stack interpreter.

## CLI

Compile the module using the normal Vanta bytecode compiler:

```vanta
fn rows() -> List[List[Int]] { return [[4,5],[9]]; }
fn total() -> Int { return rows()[0][1] + rows()[1][0]; }
fn main() { print(total()); }
```

Run the zero-argument scalar entrypoint:

```sh
python3 -m vanta compile module.vanta -o module.vbc
runtime/build/vvm run module.vbc --engine register --entry total
# 14
```

The register CLI prints guest stdout and, when applicable, a non-Unit scalar
return value in the remaining output budget. The default entry is main. The
existing default stack CLI retains its original behavior. The register backend
rejects unsupported instructions/native calls at preparation (even unreachable
instructions within the selected function graph). Unsupported unrelated user
functions do not prevent use, but their artifact bytecode is still verified.

## Reusable embedding

```python
from vanta.embed import Program, Limits

with Program.compile(
    "fn square(n:Int)->Int{return n*n;} fn main(){}",
    engine="register", entrypoint="square"
) as app:
    assert app.invoke("square", 5, limits=Limits(steps=1000)).value == 25
```

C applications call `vanta_program_load_register` with the VBC bytes and the
desired entrypoint, then use the existing invoke / timed invoke / result
functions. Other named functions on that handle are rejected. Preparation
happens once; subsequent invocations do not reverify or re-lower.

## Execution and safety

- Scalar Int64, finite Float64, Bool, Unit functions, checked arithmetic, precise
  mixed numeric comparison, correctly rounded Int/Int division, recursion and
  bounded control flow.
- UTF-8 String literals, scalar host arguments/results, concatenation,
  code-point length, comparison and bounded print output, including nested
  lists. UntrustedString is an internal opaque tag (including list nesting):
  it cannot be compared, printed, converted back to trusted text or returned
  across the host boundary.
- Internal immutable nested lists, indexing, length, deep equality and flat
  chunk merge; bounded heterogeneous nominal record primitives with typed
  field checks, depth/size caps and immutable append. Compiler-lowered
  closures, generic records and nested structured collections run through
  these primitives. No list, record or opaque handle crosses the ABI.
- Explicit native allowlist: compiler record/collection primitives, sortInts,
  binarySearch, sortedInts, sortedSearch and topInts, with runtime input
  conformance checks, checked bounds and work/allocation budgets.
- Guest Int exceptions via TRY/ENDTRY/THROW, including cross-call unwinding and
  cleanup of live register/handler state. Runtime traps, fuel exhaustion and
  cancellation are not catchable; uncaught guest values are not exposed.
- Fixed register slots plus append-only per-invocation list, string and record
  arenas; their payloads and growth are cumulatively charged. No guest pointers or cycles.
  Allocation accounting differs from the stack interpreter and is not a claim
  of exact RSS. Arena storage lasts until invocation ends.
- Cooperative deadlines and fuel/frame/live operand/list/heap budgets. Process
  isolation remains necessary for hard untrusted guest limits.

Full parity is not claimed: Bytes, packed/paged/compression/SIMD native
operations, parallelSquares and async opcodes are not supported by this
register checkpoint. Stack interpreter is still the default. No general
throughput/RSS superiority is claimed.
