# Vanta 1.1 through 1.5 development programme

Keep 1.0 promotion on main until its exact public CI and independent security sign-off complete. Development uses a separate branch (`dev/1.1`), then consecutive minor release candidates with compatibility checks. No unverified GA tag, no new guest privileges by default, no hard-coded credentials, and no general performance superiority claims. Scope expansions are incremental; native guest I/O requires an explicit capability design, not a relaxation of strict VM isolation.

| Release | Main work | Exit criteria |
|---|---|---|
| 1.1 | Trusted-host async tasks, backpressure, deadline/cancellation, bounded HTTP/TLS services and database pool with scoped credentials; guest async design and native runtime contract | Existing VBC2/3 fixtures and ABI pass; error/timeout/cancel/race and denial tests; real SQLite/DuckDB integration; representative secure API load test; no unbounded buffering or pool waits |
| 1.2 | Profile-driven memory, immutable compact layouts, buffer/arena reuse, zero-copy codecs, checked SIMD, LLVM/Cranelift feasibility spike | Compare baseline and candidate with same workload/flags; wire compatibility, tail latency/throughput/RSS evidence, ASan/UBSan/fuzz, allocation bounds |
| 1.3 | Language semantics: structured exceptions/cleanup, richer generics/maps/records, closures/modules, package lock and language tooling | AST/VM/AOT parity or explicit unsupported engines; verifier CFG/type checks; deterministic error semantics, package integrity, migration fixtures |
| 1.4 | Security-first application framework, identity/authz hooks, request validation, CSRF/SSRF, upload quarantine, replay policy, telemetry redaction, signed artifacts/SBOM/CVE advisory checks | Abuse-case and negative tests, end-to-end secure file/API demo, deployed SBOM and reviewed patch/rollback process; no claim of universal protection or automatic safe patching |
| 1.5 | Bounded distributed event processing, partitioned tasks, queue backpressure, idempotency/recovery, streaming analytics, provider integrations | Local fault injection and actual service integration where available, duplicate/out-of-order/recovery tests, bounded resources, measurable end-to-end lag and throughput |

## First 1.1 development slice (implemented)

`vanta.async_runtime.AsyncTaskScope` provides a one-owner, one-use Python 3.11+ asyncio task group, at most 64 concurrent child coroutines, at most 1024 accepted child tasks per scope, a shared monotonic deadline, sibling cancellation and join on exit. Child failures use Python ExceptionGroup semantics in the trusted host. No guest code, OS sandbox or hard preemption. Blocking I/O and tasks that resist cancellation can exceed the deadline. Do not expose exception payloads to an untrusted client.

`ByteChannel` bounds FIFO queued immutable bytes by both chunk count and total payload, blocks sends when full, supports graceful EOF and explicit abort. It does not authenticate or encrypt content, bound upstream allocations, guarantee process RSS, or replace secure_stream. Use a bounded task scope for producers and the authenticated encrypted-stream API at the security boundary. A closed channel only drains already accepted chunks; cancellation of a waiting send does not enqueue it.

```sh
python3 -m examples.v11_async_stream
python3 -m unittest discover -s tests -p test_async_runtime.py -v
```

The first seven async tests and four existing task/tooling regression tests passed locally. The source language, native VM, AOT and ABI are unchanged. Async guest syntax, native event loop, actual HTTP/2 server, connection pools, remote database integration, and service load tests remain pending. No 1.1 version or release tag has been issued.

## Workstream rules

1. Keep trusted host APIs distinct from guest runtime. Make cancellation, lifetime, ownership, budgets and failure behavior explicit.
2. Every candidate runs full cross-platform CI, compiler/verifier compatibility, sanitizer and fuzz checks. Add new native tests for any native feature. Never use an old benchmark as a new release measurement.
3. Reference workloads: synthetic credit-policy API (1.1/1.3), secure streaming file ingestion (1.2/1.4), synthetic fraud event stream (1.5). Use synthetic records and no production secrets or customer data.
4. External service integration, compliance/security review, signing trust and deployment qualification require real test environments and independent review; do not substitute mock tests for live integration.
