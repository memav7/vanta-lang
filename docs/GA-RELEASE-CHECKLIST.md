# Road to 1.0 GA

Public source availability is separate from GA readiness. The current artifact
is 1.0.0-rc2 (embedded safe-compute DSL), not a production security certification.

| Gate | Current status | Acceptance evidence |
|---|---|---|
| Linux regression | RC2 passed: 158 passed, 1 optional skip; native suites and portability passed | Repeat from clean public checkout |
| macOS arm64 | Pending actual execution | All tests and representative native AOT cases |
| macOS x86-64 / Linux arm64 | Pending actual execution | Same tests, compiler and native dependency versions |
| Optional BSON Int64 | Pending real driver dependency | CI with PyMongo installed and passing regression |
| Security review | Pending independent review | Threat model, audit findings remediated; fuzzing coverage and sanitizers |
| Isolation | Resource-limited POSIX launcher present; incomplete network/filesystem sandbox | Enforced deployment policy, denial tests and operational runbook |
| Bytecode compatibility | VBC2 extension requires matching runtime | Version/compatibility policy and migration test matrix |
| Performance | Targeted microbenchmarks available | Representative P50/P95/P99, throughput, peak RSS, fair Rust/C++/Java comparison |
| General-purpose features | Bounded DSL subset | Stable scope decision; document unsupported features rather than claim completeness |
| DB/network/streaming | Host APIs and optional provider adapters; not full guest parity | Integration tests for supported provider/version combinations, TLS and backpressure |
| Supply chain | Source inventory and signed-feed staging | Complete deployed artifact inventory, advisory freshness, locked dependencies, signed artifacts and rollback |
| Public release | Apache-2.0 selection approved | Public repository, coverage of usage patterns, release notes and security reporting |
| GA sign-off | Pending | Evidence and maintainer approval, no unresolved release blockers |

Avoid claiming general superiority over C++, Rust or Java, automated
zero-vulnerability deployments, or certified production isolation.
