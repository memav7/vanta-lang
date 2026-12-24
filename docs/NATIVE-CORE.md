# Native-core development checkpoint

Cumulative continuation of the Vanta 1.5 development foundations, starting
from 491f80b. No new Python host capabilities are added, no new guest I/O
privileges, and no source-language release or GA tag. The existing portable
VBC 2/3 reader, VBC 3 compiler output format and native embedding ABI remain
unchanged.

## Implementation

| Workstream | Implementation |
|---|---|
| Bytecode compiler | Lexical local-slot reuse across nonoverlapping scopes, with unchanged instruction order; [details and matched benchmark](NATIVE-CORE-SLOTS.md). |
| Native VM | Synchronous call argument borrowing avoids a temporary heap vector. Small local frames use four inline optional cells, large frames retain heap fallback. Original operand vector remains the default. [Measurements and trade-offs](NATIVE-CORE-VM.md). |
| Source language | A single explicit scalar generic type parameter now extends to lists, Option, Result and sorted collections; [usage and caveats](NATIVE-CORE-GENERICS.md). |
| AOT compiler | Recognizes the reversed checked addition reduction and performs conservative block proof for Int-list addition. If proof fails, replays checked additions in original order. [Proof, tests and benchmark](NATIVE-CORE-AOT-SUM.md). |

The native call argument pointer is valid only during a synchronous call while
the caller's stack cannot reallocate. Callee locals move argument values;
native functions borrow immutable input for the duration of the call.
Fuel, cumulative logical allocation charges, live stack budgets, cancellation,
frame depth and ABI validation are preserved. The four inline local cells
increase fixed C++ stack-frame footprint; not a new GC, arena or exact RSS
limit. The strict process sandbox remains independently required.

Reduction proof returns the unsigned candidate sum only after proving every
signed mathematical prefix fits Int64, starting from the exact prior result.
Proof failure retains the checked scalar recurrence, even where a later
addition would restore the final result to range. The optimization does not
disable overflow or reassociate unsafe arithmetic.

## Scope still pending

- Guest-native structured concurrency, async/await and a native event loop.
- General closures, multiple independent type parameters, generic structured
  payloads, cross-engine nested lists, general exception unwinding, and
  ownership/capture semantics.
- A direct SSA backend (LLVM/Cranelift), native register allocation and JIT.
  The current AOT compiler still emits C++17; the native VVM interprets
  portable bytecode, not JIT-generated code.
- Native memory profiling under representative services, RSS/p99 latency,
  representative matched Rust/C++ application workloads, external fuzzing,
  cross-platform CI and independent security review.

Benchmarks are microbenchmarks on one Linux shared execution environment, not
production p99 measurements. Rust tooling was unavailable. A direct C++
reference for checked reduction is a specific algorithmic baseline, not a
language-wide ranking; C++ can implement the same proof optimization.

## Verified integrated result

`make -j2 test portability-regression` completed with exit code 0 against the
selected hybrid VM and final AOT small-list path on Linux x86-64:
256 Python tests run, 254 passed, two optional-driver skips (DuckDB and pymongo),
210.442 seconds. All 16 regular native/embedding executables and two portability
checks passed, including 64 native execution cases and 20 verifier groups.
The generated AOT signed-prefix differential harness also passed GCC UBSan.
The exact final native-execute binary passed all 64 cases under ASan/UBSan
with leak detection disabled. LeakSanitizer itself could not run under this
environment's ptrace restrictions, so leak testing remains unqualified. Actual macOS/Windows/ARM and new external-service
integration were not qualified here.
