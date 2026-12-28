# Vanta 1.0.0 — stable-version promotion build

The 1.0.0 version has been prepared from RC6, commit
`7895363449afb5bcba4eb3d0c4e08d10a933c06c`. Security policies are unchanged.
The only runtime change is the additive core conversion natives described
below, which are needed for GA usability. RC6 passed all eight public CI jobs in
GitHub Actions run 51519713525. Each Linux x86-64, Linux ARM64, macOS ARM64
and macOS Intel runner passed all 201 Python tests (no skips), native and
portability suites. Both GCC and Clang sanitizer jobs passed, the verifier
completed 100,000 fuzz iterations, and the tested source archive attestation
job succeeded. See https://github.com/memav7/vanta-lang/actions/runs/51519713525.

## Changes since RC6

- **Core conversions** on every engine (interpreter, VVM, AOT, C ABI):
  `intToString`, `floatToString`, `boolToString`, floor division `intDiv`,
  and `truncateToInt`, `floorToInt`, `ceilToInt`, `roundToInt`. They're
  additive natives on the existing `CALL` opcode, so VBC3 and the C ABI v1
  are unchanged. Their names are newly reserved (see COMPATIBILITY.md). The
  shared arithmetic lives in `runtime/numeric.hpp`. They're verified by
  `tests/test_core_conversions.py` (randomized differential tests against
  Python reference arithmetic, identical fault messages and the embedding
  ABI) and by new VVM unit cases that run under the sanitizers.
- **Developer experience:** the language guide (LANGUAGE.md), a nine-step
  tour with golden outputs checked on all engines, and a self-tested
  per-platform developer preview bundle (DEVELOPER-PREVIEW.md), built by a
  new CI job.

## Supported 1.0 scope

- Bounded embedded compute and policy DSL, immutable bindings, typed scalar
  and structured values, checked arithmetic, `Option` and `Result`.
- Python AST interpreter, VBC3 compiler, verified C++17 VVM, trusted AOT
  backend for its documented subset, C embedding ABI v1 and Python wrapper.
- VBC2 historical artifact migration, VPK1/VCL1 wire formats, checked SIMD,
  compression, packed data, reusable parallel kernels and resource budgets.
- Trusted host capability APIs, secure HTTPS/CSRF/SSRF controls, bounded
  authenticated streams, scoped credentials, restricted file sanitization,
  SQLite and tested DuckDB read integration; optional vendor adapters remain
  subject to service-specific deployment and integration validation.
- Strict Linux subprocess seccomp containment is an additional defense;
  macOS resource-only execution is available for trusted workloads only.
  See GA-ISOLATION.md, SECURITY.md and COMPATIBILITY.md.
- Source inventory, offline signed advisory/manifest verification and
  patch-staging tools; these are not live CVE coverage or automatic production
  patching guarantees.

General-purpose language parity with Java/Rust/C++, unrestricted IO, full
exception unwinding, production multi-tenant sandbox certification, live
vendor-wide database validation and complete deployed binary SBOM are not
claimed. RC5 benchmark measurements are historical, not a 1.0 performance claim.

## Release state

With the core conversions added, the local Linux x86-64 build (GCC 13,
Python 3.13) passed `bash ci/verify.sh`: all 214 Python tests passed with no
skips, all 17 native suites (VVM execution: 64 checks) and the portability
regressions passed. The GCC address and undefined-behaviour sanitizer run
passed, and the changed VVM sources build cleanly under clang with
`-Werror`. The developer preview bundle passed its 26-check self-test after
extraction. The clang sanitizer job, verifier fuzzing and the macOS and ARM64
runners have not yet run on this commit; public CI must pass on the exact
commit. No new runtime performance or independent security certification is
asserted.

This is a version promotion build, not a declaration of independent security
certification. The exact 1.0.0 commit must pass public CI and artifact provenance
again before the final tag. Independent security review and operational
deployment sign-off are still outstanding; see GA-RELEASE-CHECKLIST.md and
GA-PROMOTION.md. No final tag is created or moved automatically.
