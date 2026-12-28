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

The register CLI prints a non-Unit scalar return value, not guest stdout.
The default entry is main. The existing default stack CLI retains its original
behavior. The register backend rejects PRINT, strings, native calls and other
unsupported instructions at preparation (even unreachable instructions within
the selected function graph). Unsupported unrelated user functions do not
prevent use, but their artifact bytecode is still verified.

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
- Internal immutable lists of primitive scalars and nested lists, list indexing,
  length, deep equality, chunked flat-list literals. No list, string or opaque
  value crosses the register ABI.
- Guest Int exceptions via TRY/ENDTRY/THROW, including cross-call unwinding and
  cleanup of live register/handler state. Runtime traps, fuel exhaustion and
  cancellation are not catchable; uncaught guest values are not exposed.
- Fixed register slots plus an append-only per-invocation list arena; all arena
  payloads and growth are cumulatively charged. No guest pointers or cycles.
  Allocation accounting differs from the stack interpreter and is not a claim
  of exact RSS. List storage lasts until invocation ends.
- Cooperative deadlines and fuel/frame/live operand/list/heap budgets. Process
  isolation remains necessary for hard untrusted guest limits.

Full parity is not claimed: native calls, strings/taint/bytes, printing,
structured record/native runtime capabilities and async opcodes remain
unsupported until implemented and validated. Stack interpreter is still the
default. No general throughput/RSS superiority is claimed.
