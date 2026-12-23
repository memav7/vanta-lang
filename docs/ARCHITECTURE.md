# Vanta architecture and implementation milestones

## v0.6 optimizing AOT / compact VVM / native analytics

AOT uses lexical borrow analysis for immutable parameters and aliases, small
inline or shared long strings, and opt-in-by-pattern checked reduction
lowering. VBC 2 adds compact binary native signatures and variant-tagged
values. The trusted native data layer includes bounded Zstandard, packed
filter/group aggregation and VCL1 immutable frame serialization. The source
interpreter exposes matched Zstandard (optional provider) and filtered sum
operations. See V06-PERFORMANCE.md; older sections are historical.

## v0.4 compact data

Raw immutable Bytes and compact integer data frames are implemented in the AST and AOT runtimes.
Wire buffers are shared immutably, serialized frames are reusable, and gzip operations are bounded.
Adaptive cold-page storage with a byte-budgeted hot cache is implemented in the Python host.
See COMPACT-DATA.md. General VM allocator and GC improvements remain future work.


## v0.3 performance-first AOT

A third execution path compiles a checked subset into native machine code via C++17.
It uses unboxed scalar and dense vector values with checked arithmetic, range-proven
fused reduction and optional target CPU optimization. Standalone AOT does not yet
implement native networking, credentials, files, database services, opaque types,
true heap accounting or general orchestration. See AOT-PERFORMANCE.md.


## v0.2 runtime evolution (implemented)

The original source path remains: lexer -> parser -> static checker -> AST interpreter.
A second path lowers checked source to deterministic VBC 2 bytecode; the native C++17 VVM
loads and structurally verifies it, then interprets tagged values with runtime checks.
Strings and lists share immutable payloads using reference-counted storage. A bounded
native parallel integer-square kernel demonstrates controlled multithreading.
No arbitrary host FFI, remote connectors, JIT, AOT, JVM backend, or full native GC
are present in VVM. Security and streaming backends remain trusted Python host modules.
See VBC-SPEC.md for bytecode and security boundaries.


## Design contract

The product vision is a security-first Java-like language and execution platform.
Application values are immutable by default; networking, database access, files,
and credentials are mediated through capabilities. Security failures should be
reported statically where possible and enforced at actual runtime boundaries
otherwise. Expensive IO, media analysis and cryptographic operations should use
established libraries behind dedicated runtime services.

## v0.1 architecture

    .vanta source -> lexer -> parser -> AST -> type checker -> bounded interpreter
                               |                            |
                               |                            +-> typed host natives
                               |                                (no arbitrary FFI)
                               +-> compile diagnostics

    Host libraries: security | compute | streaming | database | supply chain
    Operator plane: CLI -> source inventory -> advisory audit -> reviewable patch plan

Python is the implementation language of this release because the selected
environment has CPython and cryptography available, but no usable Rust compiler
or Java development compiler. Do not infer native/JVM speed from this prototype.
Code is not yet compiled to bytecode or machine instructions.

## Security invariants and trust boundaries

- Language code cannot import arbitrary Python modules or dynamically obtain
  host-side network or filesystem handles. Explicit native functions are
  trusted and must receive least privilege.
- Tainted input is an opaque type, not a complete whole-program information-flow
  security proof. Do not register native functions that erase taint arbitrarily.
- Interpreter limits do not protect against all computational or memory attacks.
  Use process-level isolation and resource limits.
- HTTP, DNS, upload scanner and cryptographic adapters must fail closed where
  their required security provider or policy is unavailable. Never claim that a
  magic-byte test or arbitrary scanner callback proves a document harmless.
- Database query definitions are trusted host configuration; values must be
  parameter-bound. This is not a substitute for database user permissions or
  row-level access authorization.
- Cryptographic operations use established implementations. Never invent a block
  cipher or treat transport encryption as message-level encryption.
- Secret handles cannot protect against a compromised trusted host or Python
  debugger. Production credentials belong in an independently protected broker.
- Advisory files must be verified using an external trust root. Exact matching
  is intentionally narrow; unknown vulnerability coverage remains unknown.
- Production patching must use verified artifact hashes, isolated builds,
  regression tests, canary/rollback controls, and separately approved release
  policies.

## Incremental roadmap

| Stage | Scope |
|---|---|
| 0.1 | Executable static language subset, bounded interpreter, host-side runtime prototypes, offline supply-chain tooling |
| 0.2 | Portable bytecode compiler, native stack VM, structural verifier, resource budgets, immutable shared values, parallel kernel and differential tests (delivered); typed IR/effect system remains planned |
| 0.3 | Independently sandboxed native runtime, identity broker, secure HTTP server and transport, standardized service contracts |
| 0.4 | Production DB and Kafka-compatible connectors, checkpointing, state and replay, verified encrypted messages |
| 0.5 | JVM emitter and restricted Java bridge; native compiler backend; vectorized columnar engine, profiling and reproducible benchmarks |
| 0.6 | Verified artifact provenance, real advisory ingestion, vulnerability reachability, authenticated update resolution and deployment orchestration |
| 1.0 | Independent security audit, compatibility suites, documentation, stable APIs, incident remediation and release governance |

## Acceptance benchmark design

Do not report the architectural targets as results. Test under stated hardware,
payload sizes, concurrency, CPU/RSS measurement and encryption settings.
Use p50/p95/p99 latency, goodput, error rate, allocations, peak memory, CPU and
end-to-end correctness. Compare JVM, Go and Rust reference implementations with
identical security policy and workload. Measure both warm and cold start and
include connection loss, backpressure, key rotation and restart/replay scenarios.

The previously discussed 1–5 ms internal RPC p99 and 100k+ events/sec per worker
are research targets, not achievements of this release.
