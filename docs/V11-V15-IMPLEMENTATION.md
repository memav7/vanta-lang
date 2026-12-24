# Vanta 1.1–1.5 development checkpoint

This cumulative branch starts from the 1.0 promotion commit. It is not a
qualified production release; guest language, VBC and embedding ABI versions
remain unchanged. New capabilities are explicit trusted Python host APIs,
not new guest privileges. Python 3.11+ is required.

| Milestone | Implemented code | Primary usage |
|---|---|---|
| 1.1 | Async task scope and bounded byte channel; isolated native VM subprocess supervision; secure bounded ASGI adapter; SQLite read-only pool | [HTTP](V11-HTTP-ADAPTER.md), [SQLite](V11-DB-POOL.md), `examples/v11_async_stream.py`, `vanta.async_vm.run_isolated_async` |
| 1.2 | Optimized VPK1 iterator packing with immutable output and unchanged checked wire layout | [Benchmark and code](V12-PACKED-MEMORY.md) |
| 1.3 | Local project lock with transitive source hashes and optional enforcement | [CLI](V13-PROJECT-LOCK.md) |
| 1.4 | Bounded persistent nonce replay ledger | [Integration and limitations](V14-REPLAY-LEDGER.md) |
| 1.5 | Durable bounded local event queue, leases, retries and deduplication | [Example](V15-EVENT-QUEUE.md) |

## Local integrated verification

Linux x86-64, Python 3.12.16, C++17; `make -j2 test portability-regression`:
247 Python tests run in 182.657 seconds, 245 passed, 2 skipped (optional
DuckDB driver and pymongo unavailable). All 15 native test programs and C11
embedding test passed, along with portable float and simulated MAX_INPUT
macro collision verifier checks. Actual macOS, ARM, Windows, new independent
security review, and live external database/service-load validation have not
been performed for this checkpoint. Previous release CI is not evidence for
these new features.

Host ASGI tests include real Uvicorn loopback integration. Database pool, replay
ledger and event queue tests use real local SQLite. Async VM tests launch
the actual native process and exercise timeout, output caps and cancellation.

## Performance evidence

Same 500,000-item Python host packed-integer workload; nine timed repeats
and one tracemalloc peak sample against the exact first 1.1 checkpoint.
See raw evidence in `benchmarks/v12-packed-memory-results.json`.

| Case | Baseline ms | Candidate ms | Speedup | Baseline / candidate peak MiB |
|---|---:|---:|---:|---:|
| Wide iterable | 219.69 | 163.35 | 1.34x | 11.64 / 7.82 |
| Narrow iterable | 243.30 | 144.77 | 1.68x | 4.98 / 4.51 |
| Wide list | 56.65 | 62.69 | 0.90x | Essentially unchanged |

List regression is retained in the record. Traced Python allocation peaks are
not process RSS, nor native execution performance. The shared-host results
are directional; no comparison with C++ or Rust is claimed for this slice.

## Remaining milestone gates

- 1.1: guest async semantics, native event loop, HTTP/2/streaming responses,
  remote database pools, load and tail latency tests.
- 1.2: native memory layout/arena and SIMD profiling; measured RSS and
  throughput against Rust/C++ with identical workloads; LLVM/Cranelift feasibility.
- 1.3: richer records/maps/generics, closures, cleanup semantics, full engine
  parity, packaging and LSP.
- 1.4: integrate end-to-end replay/authentication, upload quarantine and scanner,
  signed provenance, deployed SBOM/CVE verification, reviewed patch/rollback,
  and independent security assessment.
- 1.5: external message broker, fault-tolerant distributed scheduler,
  partitioning/ordering, stream analytics, replicated deduplication and actual
  service integration benchmarks. Local leases do not provide exactly-once effects.

No minor version tags are included here. Release candidates must satisfy
the roadmap's gates individually.
