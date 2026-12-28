# P0 completion development checkpoint

> Historical checkpoint. See [P0 integration status](P0-INTEGRATION.md) for the latest capabilities and open gates.

Branch `dev/p0-completion`, based on `43ece09` (`dev/p0-next`).
This is not a GA version or an assertion that all P0 gates are closed.

| Gate | Implemented | Still open |
|---|---|---|
| Higher-order functions | [Explicit first-class closures](P0-FUNCTION-VALUES.md), escaping returns, passing/aliasing/storage/capture | Arbitrary call-expression syntax, recursive self-capture, mutable references, generic nominal type arguments |
| Richer generic constraints | Finite built-in Scalar, Numeric, Ordered, Equatable domains, up to two independent parameters | User-defined traits/constraints, unrestricted generic types |
| Nested collections | Nested homogeneous nominal lists, record-backed sorted map/set/option fields and values | Raw list fields/capture in records, general map/set keys, exact memory accounting |
| Exceptions and cleanup | [Typed Int throw/catch/finally](P0-EXCEPTIONS-TASKS.md), unwind across calls, exceptional CFG verifier, AST/VM/AOT parity | Additional exception payload types, direct LLVM handlers, external security review and extended fuzzing |
| Native structured concurrency | Bounded C++ host task scope with submit/await/join, cancellation and deadline | Guest async/await grammar, continuations, scheduler-wide resource limits |
| Register VM | [Independent verified fixed-slot scalar register IR](P0-REGISTER-VM.md), branches, direct/recursive calls, fuel and cancellation; previous superinstructions retained | Default runtime integration, Float/collections/native calls/exceptions, exact allocation parity, public CLI/ABI |
| Direct LLVM | [Typed scalar CFG, finite Float and checked Int operations, calls/recursion](P0-LLVM-TYPED-SCALARS.md) | Collections, heap/runtime integration, exceptions/cancellation, native platform matrix and full isolation |
| Dense reduction | [Adaptive checked block proof](P0-DENSE-SUM.md) and matched benchmarks | Confirm suspected narrow/wide-late regressions under controlled repeated runs; Rust compiler comparison unavailable |

Exception cleanup rules intentionally differ from Java: fatal resource/security
traps do not execute guest-defined finally code. The native task scope is
trusted host-side; Vanta source does not yet have async/await syntax.

## Measured results (shared Linux x86-64 host)

- Dense intermittent wide-value sum: 35.438 ms → 7.485 ms (4.73×);
  checked C++ reference 27.361 ms. Large-workload median peak process RSS
  2,304 KiB in the tested baseline/candidate. Uniformly wide input barely
  improved. Narrow-forward and late-wide cases may regress; raw data retained.
- Register pilot: sumTo 4.032 → 3.576 ms (1.13×), callSum 42.487 → 8.299 ms (5.12×), matched in-process scalar results.
- LLVM callSum: VM 36.946 ms, LLVM 0.219 ms, C++ 0.125 ms.
- LLVM floatFold: VM 42.419 ms, LLVM 0.989 ms, C++ 0.974 ms.
- LLVM compares warm calls with matching checksums; C++ reference does not
  meter fuel. Benchmark variability and different engine overhead mean no
  language-wide speed or memory claim. Rust reference source exists; compiler
  unavailable here.

The register pilot is an internal C++ host API, not the default runtime; the two matched scalar kernels below do not establish generalized superiority.

Release remains blocked on complete guest concurrency, register VM and broader
LLVM/runtime parity, controlled performance qualification, independent security
audit and platform tests. Do not change version metadata or publish a release
tag from this branch.

## Final validation evidence

Linux x86-64, GCC 14.2, LLVM 19 (LLVM 17 smoke separately), OpenSSL 3.5.10.
`make -j2 test portability-regression` exited successfully: 291 Python
tests, 289 passed and two optional-driver skips (DuckDB, pymongo unavailable);
18 native test targets, C11 embedding and portable verifier/float checks
passed. The native exception execution suite reports 82 checks, structured
task scope 15, and scalar register VM 1,749. The ASan+UBSan runs of the VM
exception and task tests passed (LeakSanitizer disabled); the register test
passed UBSan. No ThreadSanitizer, LeakSanitizer, separate ARM/macOS host run,
independent penetration test, or Rust performance execution is claimed.
The source SBOM is refreshed; it is not a signed CVE clearance or release
attestation.
