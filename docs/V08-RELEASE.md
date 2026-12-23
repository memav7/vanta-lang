# Vanta v0.8 — core language and embedding milestone

This release is an experimental, security-oriented embedded compute DSL, not a production-certified sandbox or general-purpose Java replacement. The v0.7 artifact remains a separate immutable release. VBC2 wire format is retained, with additional native signatures; new programs need the v0.8 VM. Legacy compact-native function-name collisions retain their original user-function resolution.

## P0/P1 delivery matrix

| Priority | Feature | Delivery and limitations |
|---|---|---|
| P0 | AST/VM/AOT parity | Common core numeric, packed vector ops, validated sorted lookup and structured syntax. Float arithmetic, finite checks, exact int/int division on uint128 compilers, exact mixed numeric comparisons, and zstd VM added. AOT still supports a narrower collection/opaque/host capability subset; source DB reads remain AST-only; native task execution differs by engine. |
| P0 | Predecoded VM | Typed opcodes and numeric operands predecoded; charge logical decoded storage; string bytes and calls remain separate runtime paths. Portable VBC2 verification retained. |
| P0 | Records and tuples | Immutable nominal Int/Bool records and Int-pair tuples; source frontend checks then lowers to checked Int lists, not physical struct ABI. |
| P0 | Maps and sets | Map[Int,Int], Set[Int], 256-item cap, duplicate rejection, immutable, linear lookup. Not generic hash tables. |
| P0 | Enums, matching, Result | Nominal fieldless unit enum variants; exhaustive enum/Result matching, Result[Int,Int]. No payload variants outside Result, no arbitrary generic Result, no exception propagation operator. |
| P0 | O(log n) lookup | SortedInts validates once, immutable view; first duplicate lower-bound result or -1. Legacy binarySearch retains full sortedness validation per call. |
| P0 | C/C++/Python embedding | ABI v1 scalar functions, verified bytes, bounded execution/output, typed values, explicit destroy, sanitized statuses; no partial output on failure. Caller handles trusted source provenance and process isolation; raw VBC does not preserve nominal annotations. |
| P0 | Linux/macOS portability | Linux x86_64 tested; forced portable floating parser tested on Linux; ci/verify.sh and workflow for Linux/macOS. Actual macOS/ARM test not executed in this environment. |
| P1 | Modules/imports | Local import prefix, bounded 32 files/256 KiB, cycles and path escapes denied, flat namespace, trusted operator project files. No remote packages or version manager. |
| P1 | Generics/closures | Explicit Int/Bool generic specialization; no capturing closures, general generic nested types, generic constraints or complete monomorphization system. |
| P1 | Structured concurrency | Trusted Python host TaskScope; bounded worker/submission count, deadline, join-on-exit, cooperative cancellation, fail sibling signal. Native packed compute reuses pool and small parallelSquares takes serial path. No guest async syntax or hard preemption of arbitrary host callback. |
| P1 | Tooling | Indentation formatter, checked expression REPL, local named Bool tests through native embed; no LSP or debugger. |

## Safety
- Source bindings remain immutable by default; legacy opaque native values cannot be printed, compared or indexed unless the approved function allows it.
- Structured nominal checking occurs before lowering. Raw handcrafted VBC is a typed core, not a faithful nominal source-level representation. Embedding rejects compiler internal entrypoints and host chooses explicitly allowed scalar entrypoints. Use trusted source provenance and verify signed production artifacts independently.
- Resource budgets are logical and cumulative; OS RSS/thread stacks/library internals and external wall-clock limits require independent control. Zstd native accounting reserves conservative workspace; repeated calls may hit a budget even if peak RSS is low.
- Do not expose host task/thread APIs to untrusted guest callables. Scope deadlines are cooperative and join may wait on a hung trusted task; require bounded I/O.
- Database adapter, TLS and SBOM caveats from v0.7 remain; complete deployed-artifact inventory, full CVE patch deployment/rollback, native crypto/network/DB bridge, and broad upstream candidate backlog are not delivered as production features.
- Compiler flags and module manifests are trusted operator inputs. No remote package fetch in guest.
- C++ AOT native binary is not an OS sandbox.

## Benchmark

250,000 iteration integer loop, same VBC2 bytecode, checksum 250000, GCC -O2 -DNDEBUG -pthread, 15 shuffled process trials (includes launch, verification and execution). v0.7 median 96.748 ms; v0.8 41.050 ms; 2.357x. Raw samples in benchmarks/v08-vm-dispatch-results.json. Workload does not establish general-purpose language performance or a C++/Rust win.

Validated sorted lookup: 1,024 resident sorted integer list, 300 lookups, identical checksum 44850, median 11 trials excluding warmups, includes launch and verification. Legacy 4.9713 ms vs validated 3.2341 ms (1.54x) in this test run. Benchmark intentionally compares old O(N)-validate-every-call API and new O(log n)-lookup API; not a general throughput number. See benchmarks/v08-sorted-results.txt.

## Try it

```sh
make test
python3 -m vanta run examples/v08_structured.vanta
python3 -m vanta run examples/v08_structured.vanta --engine vm
python3 -m vanta aot examples/v08_structured.vanta -o build/structured
build/structured
python3 -m vanta run examples/v08_modules/main.vanta --engine vm
python3 -m vanta fmt examples/v08_structured.vanta
python3 -m vanta repl
python3 -m vanta test examples/v08_tests.vanta
make embed
```

For host ABI use vanta/embed.py and docs/EMBEDDING.md. Full test build requires Python 3.11+, C++17, zlib, libzstd, OpenSSL, optional Python zstandard/cryptography for their host operations. The new v0.8 tests augment rather than replace the v0.7 regression suite.

## Remaining priorities
Full generic data structures and closures, native compact record layouts, verified type-level ABI for structured host I/O, true guest async/structured task scopes, robust LSP/debugger/package manager, macOS/ARM live test results, broader Float/list parity, and production security/OS sandboxing. LLVM/Cranelift and a versioned typed IR are P2 following language stability. No attempt was made to implement all 40 upstream candidates in this milestone.
