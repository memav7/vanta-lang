# P0 native-core development checkpoint

> Historical checkpoint. See [P0 integration status](P0-INTEGRATION.md) for the latest capabilities and open gates.

Base: `bc96a5d` (`dev/native-core`). Branch: `dev/p0-next`.
This is a development checkpoint, not a release or GA qualification. Version metadata is unchanged.

## Implemented and scoped

| Priority | Implementation | Remaining release gate |
|---|---|---|
| Closures | [Explicit snapshot captures, checked lifting and direct calls](P0-GENERICS-CLOSURES.md) | First-class escaping function values, higher-order parameters, lifetime and ownership accounting, closure recursion |
| Richer generics | Two independent scalar parameters with bounded specialization, nested generic lists | Arbitrary type arguments, generic records/maps, constraints, diagnostics and specialization size |
| Nested immutable collections | [Shared immutable AOT nested scalar lists](P0-NESTED-COLLECTIONS.md), source/VM/AOT parity | Nested non-scalar leaves, general maps/sets, total native allocation accounting |
| Register VM | [Guarded decoded local-register superinstructions](P0-VM-SUPERINSTRUCTIONS.md) | Full register IR, general expression and call lowering, typed verifier, controlled mode optimization |
| SSA / native backend | Direct LLVM scalar pilot, checked signed overflow, VM-equivalent scalar fuel, optimized SSA, machine code | Calls, Float, containers, typed runtime ABI, cancellation, platform matrix and isolation |
| Scalar performance | Matched dispatch benchmark against the base | Dense wide-integer reduction regression remains open |
| Native async/await | Not implemented | Bounded task scheduler, suspend/resume representation, cancellation and structured child joins |
| General exceptions | Not implemented; existing typed Result and propagation retained | Typed throw/catch/finally and cleanup on all exits |

## Direct LLVM scalar pilot

Requires Linux x86-64, a trusted installed LLVM shared library (17 or 19 discovery)
and C linker. Compile a selected source function to a PIC shared object;
the code does not pass through C++ source.

```sh
python3 -m vanta llvm-aot examples/p0_llvm_scalar.vanta --function sumTo -o /tmp/sum.so --emit-optimized-ir /tmp/sum.ll
python3 -c 'from vanta.llvm_scalar import Kernel; print(Kernel("/tmp/sum.so",1).invoke(100))'
```

The subset has Int parameters and Int return, internal Bool values, local variables,
branches, loops, checked add/subtract/multiply/negate and comparisons. The compiler
checks source types and stack flow, then verifies IR before and after optimization.
Fuel charges cover function entry and scalar argument/result conformance, each
executed instruction and scalar equality checks. The host wrapper checks scalar
argument range, arity and fuel range. Calls, division, modulo, Float, dynamic
collections, I/O and arbitrary LLVM IR input are rejected or unsupported.

The resulting library is **trusted native code**, not a sandbox. Fuel does not
provide cancellation, wall-clock limits, process isolation or a full memory
budget. Load only trusted generated libraries. The LLVM library, linker and
output location must be controlled by the operator.

The [matched scalar LLVM benchmark](../benchmarks/p0-llvm-scalar-results.json) records nine interleaved warm embedding calls (100,000 loop iterations, identical checksum and fuel limit). Compilation is excluded; the Python VM/LLVM host wrappers differ. This is one scalar kernel on a shared Linux host, not a language-wide comparison.

## Unfinished P0 acceptance gates

* Native structured concurrency: deterministic task and queue limits, bounded
  suspension state, parent-owned children, mandatory joins on scope exit,
  propagation of cancellation/deadline and safe teardown. No unbounded guest
  OS threads or implicit network/filesystem authority. Stress tests for races,
  cancellation, backpressure, resource exhaustion and cleanup.
* Exceptions: typed throw/catch/finally, verified handler tables, correct
  unwinding across calls, deterministic cleanup on return and exception;
  overflow and budget/cancellation traps must remain fatal, not catchable
  application errors. Cleanup must itself be bounded. Differential tests,
  fuzzing, and stable ABI error mapping required.
* Full register and LLVM lowering: shared typed IR and verifier, precise
  fuel/trap semantics, differential testing and Linux/macOS/ARM matrix.
* Performance: matched repeated scalar and dense-width reduction measurements,
  allocation/RSS and cold/hot latency, controlled mode, no security policy
  regressions. Do not infer language-wide superiority from a microbenchmark.

No new release tag until these gates and existing security/release criteria pass.
