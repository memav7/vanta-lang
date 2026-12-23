# Revised v0.8 target: usable secure embedded DSL

This explicitly responds to the v0.6 external review supplied by the user. The longer-term general-purpose language remains the goal; the immediate adoption milestone is a safe embedded policy/data-compute language. The separate 40-item upstream board review is in V08-ROADMAP.md. This document supersedes that list's execution order, not its evidence or candidate inventory.

## Stage A — release blockers before adding features

| Order | Deliverable | Acceptance gate |
|---|---|---|
| 1 | Versioned language capability matrix and semantic specification | Every shared operation has one type/overflow/float/error/resource contract; unsupported features fail at compile time. |
| 2 | Engine parity: Float, division, packed filters, zstd | AST/VVM/AOT differential golden cases and malformed-input tests; explicitly version bytecode changes. v0.7 integrated packed filter; Float AOT and Zstd VVM remain. |
| 3 | Portable build | Linux x86_64 and ARM64; macOS arm64/x86_64 CI where available; portable locale-independent numeric parser and check maximum input/stack limits. Do not claim Apple compatibility without running it. |
| 4 | Decode bytecode operands once | Verified typed instruction storage; no numeric operand reparsing in hot loops; fuzz decode/verifier; same instruction/step semantics. |
| 5 | Sorted immutable collection | Explicit SortedInts/SortedPacked construction validates once in O(N), lookup O(log N). Keep checked legacy binarySearch; no silently skipping validation. |
| 6 | Predictable CPU task scheduling | Serial fast path for small workloads; bounded reusable worker pool, cancellation/deadline and no nested deadlocks. |
| 7 | Three-engine semantic and performance CI | Cross-engine property tests, sanitizer builds, fuzz malformed wire/bytecode; correctness and bounded memory first, then p50/p95/p99 and peak RSS. |

## Stage B — minimum useful language

1. **Record/struct and tuple:** named immutable fields, construction and access; fixed layouts where possible; canonical fieldwise serialization. Exhaustive type checks.
2. **Enum/tagged union and exhaustive match:** compiler rejects missing branches; never reinterpret memory; ABI not tied to raw object layout.
3. **Immutable generic Map[K,V], Set[T], Option[T]:** bounded sizes, stable deterministic iteration explicitly specified; safe lookups without null. Start with validated key types.
4. **Result[T,E] and explicit propagation:** distinguish recoverable, typed errors from fatal resource-limit/verification traps that guest code may not catch. Avoid leaking sensitive diagnostics. Rust [#84277 / RFC3058](https://github.com/rust-lang/rust/issues/84277) and WG21 [P0323R12](https://www.open-std.org/Jtc1/sc22/wg21/docs/papers/2022/p0323r12.html) are useful precedent.
5. **Module/import system:** local, versioned modules; reject import cycles and path escape; no network package fetch in the interpreter. Generics beyond List, closures and lambda capture design follow foundational records/errors.
6. **C ABI + Python/C++ host SDK:** engine-independent compile, verify, execute and dispose; typed input/output; deterministic error ABI, owned/borrowed buffer contract, cancellation and resource budgets. Trusted host capabilities for approved DB, network, upload and secret references. No unconstrained guest filesystem, stdin or raw sockets.
7. **Simple standard library + tooling:** formatter, diagnostics with line/column/source span, REPL/test runner; language server and debugger after grammar and ABI stabilize. Lockfile/package signing and provenance before network registry.

## Stage C — integrate the 40 board candidates

Only after vertical slice A/B passes, implement the shared P0 security and lifecycle requirements from V08-ROADMAP (bounded deserialization/TLS/file intake, credential and capability boundaries, verified patch staging, DB pooling, scoped tasks). The rest of the 40 are ranked candidates, not a promise to ship all in one release. General-purpose I/O and LLVM/Cranelift evaluation follow a stable IR and an explicit safe native calling convention; C++ AOT remains a useful baseline, not a flaw in itself.

## Practical adoption demonstration

A host registers a compiled rule and named capability; invokes it with a typed immutable record, a deadline and memory quota; receives a typed Result. Example target syntax (design only, not runnable in v0.7):

```vanta
record LoanApplication {
    income: Int,
    requested: Int,
    riskBand: String
}
enum Decision { Approve, Review, Decline }
fn decide(a: LoanApplication) -> Decision {
    if a.income <= 0 { return Decision.Decline; }
    if a.requested > a.income { return Decision.Review; }
    return Decision.Approve;
}
```

For real underwriting, business rules must be separately validated; this toy example only demonstrates language ergonomics.

## Verification of review points against current tree

- v0.7: packedSumWhere and packed integer SIMD operations span supported engines. Source fallback is scalar. The three-engine tests cover a shared example. Zstd remains source/AOT only.
- AOT does not yet support Float or general division. Native VM's hot loop still parses textual numeric arguments. Portable macOS build is unverified; treat the external report as a regression target rather than declaring a specific build fix.
- binarySearch validates sorted input on every call in all three engines, which makes worst-case cost O(N). SortedInts changes the contract explicitly and preserves safety.
- List limits, VBC verifier stack cap, and resource-related failures are intentional limits in the sandbox; expose them clearly and use bounded streaming/packed values instead of increasing limits indiscriminately.
- v0.7 reusable pool is used by packed parallel dot only; older parallelSquares and full scheduler still need improvement.
- Source DB named reads, host NoSQL and TLS are deliberately constrained. Remote drivers, endpoint policy, real socket scheduling and native DB bridge are not yet production verified.
