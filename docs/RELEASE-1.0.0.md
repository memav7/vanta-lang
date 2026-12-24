# Vanta 1.0.0 — stable-version promotion build

The 1.0.0 version has been prepared from RC6, commit
`7895363449afb5bcba4eb3d0c4e08d10a933c06c`, without changes to runtime
algorithms or security policies. RC6 passed all eight public CI jobs in
GitHub Actions run 51519713525. Each Linux x86-64, Linux ARM64, macOS ARM64
and macOS Intel runner passed all 201 Python tests (no skips), native and
portability suites. Both GCC and Clang sanitizer jobs passed, the verifier
completed 100,000 fuzz iterations, and the tested source archive attestation
job succeeded. See https://github.com/memav7/vanta-lang/actions/runs/51519713525.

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

The local 1.0.0 build passed `make -j2 test portability-regression`: 199 of
201 Python tests passed; two optional database driver tests were skipped
locally because the dependencies are not installed. All 17 native suites
and portability regressions passed. The CLI, metadata and native VM report
1.0.0; RC3 collection and RC4 encrypted stream examples passed. No new
runtime performance or independent security certification is asserted.

This is a version promotion build, not a declaration of independent security
certification. The exact 1.0.0 commit must pass public CI and artifact provenance
again before the final tag. Independent security review and operational
deployment sign-off are still outstanding; see GA-RELEASE-CHECKLIST.md and
GA-PROMOTION.md. No final tag is created or moved automatically.
