# Road to 1.0 GA

Public source availability is separate from GA readiness. The current artifact
is the 1.0 Developer Preview, release candidate 1.0.0-rc7, for a bounded embedded compute DSL, not a production security certification. RC6 commit `7895363449afb5bcba4eb3d0c4e08d10a933c06c` passed every job in GitHub Actions run 51519713525 (https://github.com/memav7/vanta-lang/actions/runs/51519713525). The 1.0.0 candidate commit `52b1dde` (core conversions, tour and developer preview on top of RC6) passed all 12 jobs in GitHub Actions run 52331129718 (https://github.com/memav7/vanta-lang/actions/runs/52331129718), attempt 2. The first attempt's macOS jobs were cancelled before getting a runner and were re-run unchanged. Any later commit, including documentation-only ones, needs its own green run before tagging, and final sign-off is still required. The rc7 rename commit, which changes only version strings, bundle names and docs, needs its own green run. See RC7-RELEASE.md and GA-PROMOTION.md.

| Gate | Current status | Acceptance evidence |
|---|---|---|
| Linux regression | `52b1dde` public x86-64 and ARM64 (run 52331129718): all 214 Python tests (no skips) and native/portability suites passed | Reverify if the tagged commit differs |
| macOS arm64 | `52b1dde` public (run 52331129718): all 214 Python tests (no skips) and native/portability suites passed | Reverify if the tagged commit differs |
| macOS x86-64 | `52b1dde` public (run 52331129718): all 214 Python tests (no skips) and native/portability suites passed | Reverify if the tagged commit differs |
| Optional BSON Int64 and DuckDB | `52b1dde` CI ran both driver tests without skips across all four runners | Live remote vendor tests separate |
| Security review | `52b1dde` GCC and Clang ASan/UBSan jobs passed, including the 64 VVM execution checks with the new conversion edge cases; 100,000 libFuzzer verifier iterations completed | Independent security review remains pending |
| Isolation | RC6 strict Linux seccomp denial tests passed on x64 and ARM64; macOS strict fails closed and trusted fallback tested | Independent review and operational cgroup/UID/namespaces deployment |
| Bytecode compatibility | Historical RC2 golden files, current VBC3 and ABI migration tests pass | Final 1.0 scope/compatibility sign-off |
| Performance | RC5 benchmarks historical; RC6 revalidates packed frame CRC with O(n) work. The rc7 re-run (RC7-PERFORMANCE.md) on a shared 4-core VM validated every output: AOT is on par with C++, Rust (first measured) is about 0.5 ms faster cold, VVM is 1.8 to 6.2 times slower than C++, and there's no visible regression after the core conversions | Controlled representative benchmark, including tail/RSS and Rust/C++/Java |
| General-purpose features | Bounded DSL only; other features not GA scope | Explicit supported scope and limitations |
| DB/network/streaming | Host APIs, leases, encrypted streams, quarantine, sealed registry, SQLite tests; live vendor integration incomplete | Validate vendor/version combinations, TLS, KMS, replay and backpressure |
| Supply chain | `52b1dde` source archive attested (Sigstore build provenance, `vanta-source.zip` sha256 `2332933a0f5c8e7c377a252dee44f126d08e11b713ed9c845c2f0c5b98f27db8`); detached manifest verification, advisory freshness and source inventory tests passed | Attest the exact tagged commit; production trust roots, complete deployed inventory, locked dependencies and rollback runbook |
| Public release | Apache-2.0 selection approved | Public repository, coverage of usage patterns, release notes and security reporting |
| Developer documentation | Language guide (LANGUAGE.md) with documented 1.0 limitations; nine-step tour with golden outputs checked on interpreter, VM, AOT and Python embedding (tests/test_tour_examples.py) | Review by a developer outside the project; confirm the limitations list is acceptable for 1.0 |
| Developer preview | `ci/devpreview.sh` builds a self-contained bundle per platform, extracts it and runs a 26-check self-test. Run 52331129718 built and self-tested (26/26) bundles for linux-x86_64, linux-arm64, darwin-arm64 and darwin-x86_64 and uploaded them as workflow artifacts | Collect preview feedback; signed binary artifacts before GA (bundle checksums are currently unsigned) |
| Language usability | Fixed before GA: core conversions `intToString`/`floatToString`/`boolToString`, floor `intDiv` and `truncate`/`floor`/`ceil`/`roundToInt` on all engines (tests/test_core_conversions.py: about 2,200 randomized and edge cases against Python reference arithmetic, identical faults, C ABI). `sortedMap`/`sortedSet` still require pre-sorted keys (documented) | Verified on all four runners and both sanitizers in run 52331129718; maintainer sign-off on the new reserved names |
| GA sign-off | Pending | Evidence and maintainer approval, no unresolved release blockers |

Avoid claiming general superiority over C++, Rust or Java, automated
zero-vulnerability deployments, or certified production isolation.
