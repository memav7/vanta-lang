# Vanta 1.0.0-rc7 — security-first embedded compute language

**Vanta 1.0 Developer Preview (1.0.0-rc7), GA pending:** [release notes](docs/RC7-RELEASE.md), [developer preview](docs/DEVELOPER-PREVIEW.md), [rc7 performance](docs/RC7-PERFORMANCE.md), [RC6 hardening](docs/RC6-RELEASE.md), [strict Linux isolation](docs/GA-ISOLATION.md), [release trust](docs/RELEASE-TRUST.md), [compatibility policy](docs/COMPATIBILITY.md), [remaining GA gates](docs/GA-RELEASE-CHECKLIST.md). Earlier milestones: [RC3 language/runtime](docs/RC3-LANGUAGE-RUNTIME.md), [RC4 host security](docs/RC4-HOST-SECURITY.md), [RC5 performance](docs/RC5-PERFORMANCE.md). Vanta is an embedded compute DSL, not a certified production sandbox or general-purpose Java replacement.

Vanta is an original security-first embedded compute language. It includes
a Python source interpreter, a checked portable bytecode compiler and a
standalone C++17 virtual machine (VVM). Both engines execute the same supported
source language. VVM's executable is compiled to native machine code; it
interprets bytecode; the separate AOT toolchain emits C++ for the checked subset. The VVM itself does not JIT-compile.

This is not a production sandbox, Java replacement, or security-certified
runtime. The earlier security, database, streaming and supply-chain prototypes
remain in the Python host library. The native VVM deliberately exposes only
a small set of approved computational operations; it does not run arbitrary
Python host capabilities or perform remote network/database/file I/O.

## Road to 1.0 GA

[![Verify Vanta](https://github.com/memav7/vanta-lang/actions/workflows/verify.yml/badge.svg?branch=main)](https://github.com/memav7/vanta-lang/actions/workflows/verify.yml)
[![GA gates](https://img.shields.io/github/milestones/progress/memav7/vanta-lang/1?label=GA%20gates)](https://github.com/memav7/vanta-lang/milestone/1)

Progress is tracked in [issue #1: 1.0 GA release gates](https://github.com/memav7/vanta-lang/issues/1), with evidence in [GA-RELEASE-CHECKLIST.md](docs/GA-RELEASE-CHECKLIST.md).

| Status | Gates |
|---|---|
| Passing (reverify on the tag) | Linux and macOS x86-64 regression in CI, macOS arm64 by maintainer-run local tests; optional BSON/DuckDB drivers |
| Done in code, needs sign-off | Bytecode compatibility, language usability, bounded scope, public release |
| In progress | Signed developer-preview bundles, tag-to-release supply chain |
| Needs outside review or hardware | Independent security and isolation review, outside docs review, controlled benchmark, live DB/network vendor tests |
| Final | Maintainer GA sign-off |

## Start here

- **[Developer preview](docs/DEVELOPER-PREVIEW.md)**: a prebuilt, self-tested bundle for Linux and macOS. `make dev-preview` builds one locally.
- **[Language guide](docs/LANGUAGE.md)**: types, control flow, records, enums, errors, built-ins, limits and known 1.0 limitations.
- **[Tour examples](examples/tour)**: nine runnable programs whose outputs are checked on the interpreter, VM and AOT (`make tour`).

```sh
make runtime embed
python3 -m vanta run examples/tour/06_policy.vanta --engine vm
python3 examples/tour/09_embed_policy.py
```

## Usage and contribution

- [Usage patterns and executable examples](docs/USAGE.md)
- [Language guide](docs/LANGUAGE.md) and [developer preview](docs/DEVELOPER-PREVIEW.md)
- [GA acceptance checklist](docs/GA-RELEASE-CHECKLIST.md)
- [Security policy](SECURITY.md) and [Contributing](CONTRIBUTING.md)
- [Apache-2.0 license](LICENSE)

## Historical v0.8 changes

- Typed immutable records (Int/Bool), fieldless enums, Int pairs, bounded Int maps/sets, exhaustive matching and Result[Int,Int]; shared source lowering for AST, VM and AOT.
- Int/Bool generic function specializations; no general closures or generic collection types.
- Predecoded VVM instructions; Float AOT support with checked arithmetic and mixed comparisons, Zstd on VM, validated SortedInts with logarithmic lookup.
- Versioned native C ABI and Python/C++ examples, scalar typed inputs/results and bounded verified bytecode execution.
- Local modules, indentation formatter, expression REPL and named test runner; trusted host task scopes with cooperative deadline/cancellation.
- [v0.8 implementation matrix and benchmarks](docs/V08-RELEASE.md), [embedding SDK](docs/EMBEDDING.md). Cross-platform CI definition included, actual macOS/ARM execution remains unverified.

```sh
make test
python3 -m vanta run examples/v08_structured.vanta
python3 -m vanta run examples/v08_structured.vanta --engine vm
python3 -m vanta aot examples/v08_structured.vanta -o build/structured
build/structured
python3 -m vanta test examples/v08_tests.vanta
```

## Previous v0.7 release

- Packed integer SIMD reductions, dot product and adaptive-width addition with automatic AVX-512/AVX2 and scalar fallback (ARM NEON implementation not verified on ARM).
- Common source, VM and AOT vector operations; native reusable worker pool for AOT packed parallel dot. The source engine uses a scalar equivalent.
- SQLite-verified named SQL reads, optional SQL/NoSQL provider adapters, typed bound parameters and scoped secret references. DB language bridge is source-interpreter-only and accepts a trusted operator manifest; remote providers require real integration verification.
- OpenSSL TLS 1.3 host transport over bounded memory BIOs, not yet full socket-based server or a guest network primitive.
- [v0.7 benchmarks and implementation scope](docs/V07-PERFORMANCE.md).
- [40 upstream-informed backlog items](docs/V08-ROADMAP.md) and [revised v0.8 core-language priorities](docs/V08-CORE-LANGUAGE.md).

```sh
make test
python3 -m vanta run examples/v07_simd.vanta
python3 -m vanta run examples/v07_simd.vanta --engine vm
python3 -m vanta aot examples/v07_simd.vanta -o build/vector --native-cpu
build/vector
```

Full test build needs zlib, Zstandard and OpenSSL development libraries. This is
an experimental secure-compute DSL, not a production-grade sandbox or a
general-purpose language yet. The engines share a checked subset, not full
feature parity.

### Named database capability example

Operator configuration is kept out of guest source. Example JSON with an
existing SQLite database and one named read:

```json
{"profiles":[{"name":"analytics","driver":"sqlite","database":"/path/to/ledger.db"}],
 "credentials":{},
 "reads":[{"profile":"analytics","operation":"amounts",
 "sql":"SELECT amount FROM ledger WHERE merchant=? ORDER BY id",
 "params":["String"],"columns":[["amount","Int"]]}]}
```

```vanta
fn main() {
    print(packedSum(dbReadIntsByText("analytics","amounts",["merchant1"])));
}
```

Run with `python3 -m vanta run program.vanta --db-config manifest.json`.
Only an operator supplies the manifest, SQL, database endpoint, CA and
credential references. Guest code cannot select arbitrary SQL or location.
Credentials are looked up by registered VANTA_* environment-variable names.
See tests/test_db_bridge_v7.py for an executable SQLite example.

## Previous v0.6 release

- AOT immutable function parameters borrow caller values; safe immutable
  aliases and loop snapshots borrow within lexical scope. AOT String uses
  23-byte inline storage and shared immutable long strings.
- AOT recognizes simple checked integer sum and sum-of-squares loops and
  lowers them to optimized reductions. No arbitrary reassociation.
- Native VVM now supports the v0.5 Bytes, PackedInts, PagedPacked and GZIP
  operations, preserving the VBC 2 grammar and opaque guards. Tagged variant
  cells avoid simultaneously allocating all runtime payload fields.
- Fused packed range-filter sum, native bounded grouped aggregation,
  immutable VCL1 two-column framing and callback-based streaming serialization.
- Optional bounded Zstandard support in source/AOT plus native host API.
  The source interpreter needs the optional Python zstandard package and AOT
  programs using Zstandard need development headers and libzstd.
- Native bytecode VM requires zlib. Full `make test` also requires libzstd.

```sh
make test
python3 -m vanta run examples/v06_auto_reduce.vanta
python3 -m vanta aot examples/v06_auto_reduce.vanta -o build/reduce --native-cpu
build/reduce
python3 -m vanta run examples/compact_compute.vanta --engine vm
```

See [v0.6 runtime and performance report](docs/V06-PERFORMANCE.md) for
actual benchmark methodology, measured results and explicit limitations.
No native network or database connector or production sandbox is claimed.

## Previous v0.5 release: memory and execution

- Native AOT immutable List[Int] aliases, parameters and snapshots share backing
  storage. Sorting and top-K still return independent immutable values; top-K
  allocates only its result size.
- Checked packedSum and packedSumSquares operate directly over packed bytes.
  Narrow widths admit compiler vectorization without expanded int64 buffers.
- Adaptive GZIP/raw pages with a bounded native hot cache, exposed as
  packPages, pagedCount and pagedAt in source and AOT.
- Bounded incremental GZIP and a reusable scratch arena are native host APIs.
  Neither is a production allocator, network transport, cryptographic channel
  or global garbage collector. The VVM bytecode format remains 0.2.

```sh
make test
python3 -m vanta run examples/compact_compute.vanta
python3 -m vanta aot examples/compact_compute.vanta -o build/compact-compute --native-cpu
build/compact-compute
```

See [the v0.5 benchmark and runtime notes](docs/V05-PERFORMANCE.md) for
measured comparisons, workload-specific regressions and reproduction commands.
Rust source is included in the harness but no rustc was available for timing.

## New: compact binary data and in-memory gzip

V0.4 adds raw immutable Bytes, strict explicit ASCII/Latin-1/UTF-8
conversions, adaptive 8/16/32/64-bit packed integer buffers, a validated
zero-copy little-endian VPK1 wire format and bounded gzip. The source
interpreter and native AOT share the same data API and binary format. The
Python host adds an adaptive compressed page store with bounded LRU cache.

```sh
python3 -m vanta run examples/compact_data.vanta
python3 -m vanta aot examples/compact_data.vanta -o build/compact-data
build/compact-data
```

Native AOT requires zlib development headers and library; `-lz` is linked
automatically. See `docs/COMPACT-DATA.md` for trust boundaries and measured
benchmarks. V0.6 extends the verified VBC 2 engine with these opaque data types.

## Checked AOT native compilation

V0.3 adds the experimental ahead-of-time backend alongside the original AST
interpreter and VVM bytecode engine. It generates C++17 from checked Vanta
source and invokes the trusted system C++ compiler to produce a standalone
machine-code executable. AOT supports a restricted Int/Bool/String/Unit/List[Int]
subset and explicit command-line integer/fused reduction natives, not arbitrary
host capabilities.

```sh
python3 -m vanta aot examples/hello.vanta -o build/hello-aot
build/hello-aot
python3 -m vanta aot examples/fused_reduction.vanta -o build/fused --native-cpu
build/fused 1 -2 3
```

See `docs/AOT-PERFORMANCE.md` for the one-pass overflow-proven reduction,
benchmarks, the equivalent optimized C++ control and security boundaries.
Native AOT is not a sandbox and does not have complete memory accounting.

## Quick start

Requirements: Python 3.11+, Make, and a C++17 compiler/standard library with
floating point `std::from_chars` and `std::to_chars`. The native build was
tested with GNU C++ 14.2 on Linux. On macOS use a compatible C++ toolchain
(e.g. a recent Homebrew GCC if the installed Apple toolchain does not provide
the required floating point conversion functions). The archive contains
portable source; build VVM for your OS and CPU.

```sh
# Original AST interpreter (no C++ build required)
python3 -m vanta run examples/hello.vanta

# Build and use native VVM
make runtime
python3 -m vanta compile examples/hello.vanta -o build/hello.vbc
runtime/build/vvm verify build/hello.vbc
runtime/build/vvm run build/hello.vbc

# Or let the CLI compile and invoke the native VM
python3 -m vanta run examples/hello.vanta --engine vm

# Native ordered parallel square kernel
python3 -m vanta run examples/native_parallel.vanta --engine vm

# Entire Python and C++ regression suite
make test
```

For optional AES-GCM streaming encryption, signed advisories and dependency
metadata for the Python host modules, install approved packages in an isolated
environment (`python -m pip install '.[crypto,inventory]'`).

### Execution mode boundaries

| Engine | Execution | Host access |
|---|---|---|
| AST interpreter | Python tree-walking evaluator, source checked on each run | Explicit trusted Python native adapters |
| VVM | Standalone C++17 bytecode interpreter, native executable | Fixed built-in compute operations only |

Both enforce checked Int arithmetic, immutable values at language level,
restricted opaque-value printing, and resource limits. The VVM adds independent
structural bytecode verification, tagged runtime checks, uninitialized local
rejection, output and cumulative allocation budgets. Bytecode is not signed by
default and can bypass source-only checking; use OS isolation for untrusted
programs. See `docs/VBC-SPEC.md`, `docs/RUNTIME-BENCHMARK.md`, and
`docs/TEST-RESULTS.txt`.

## Source language

```text
fn square(n: Int) -> Int {
    return n * n;
}

fn main() {
    let numbers: List[Int] = [7, 2, 9, 1];
    let sorted = sortInts(numbers);
    print(sorted);
    var total = 0;
    for n in numbers {
        total = total + square(n);
    }
    print(total);
}
```

- Explicitly typed functions and inferred or annotated bindings.
- `let` is immutable; `var` explicitly permits rebinding.
- Primitive values and immutable lists. Static diagnostics include source positions.
- `untrusted("...")` produces an opaque UntrustedString; arbitrary printing or
  passage to a String-typed native function is rejected.
- User programs cannot import Python or invoke arbitrary host APIs. Host
  registration of named, explicitly typed native functions is the capability
  boundary of this interpreter. **It is not OS isolation.**
- Interpreter step, recursion, value, and list limits are partial resource guards,
  not a guarantee of process memory, execution time, or isolation.

## Software supply chain

```sh
python3 -m vanta sbom --root . --output build/vanta.sbom.cdx.json
python3 -m vanta audit --sbom examples/synthetic-sbom.json \
  --advisories examples/synthetic-advisories.json --allow-unsigned
python3 -m vanta patch --sbom examples/synthetic-sbom.json \
  --advisories examples/synthetic-advisories.json --allow-unsigned
```

The second command intentionally returns exit status 2 for a matching synthetic
advisory. The third generates a remediation plan only. The supplied example
is **not a real CVE database**.

Use `--signature advisory.ed25519 --public-key trusted-public.pem` instead of
`--allow-unsigned` for production-style input verification: this verifies an
Ed25519 signature over exact advisory JSON bytes against a separately trusted
public key. Dataset authentication does not prove its freshness or completeness.

The CycloneDX-format inventory covers source files and observed optional
Python dependency metadata. It is not a complete deployable-image SBOM.
CVE matching is exact-version matching against a supplied dataset, not live
OSV/NVD/CISA ingestion, package range evaluation, or reachability analysis.
There is no claim of absence of vulnerabilities when no matches are found.
Remediation proposals never fetch or execute untrusted packages or deploy code.

## Module map

| Module | Intended implementation |
|---|---|
| `vanta.lang` | Lexer, parser, checker, AST execution, limits, opaque untrusted values |
| `vanta.security` | Host-side CSRF, controlled outbound HTTPS, credential and upload policy |
| `vanta.compute` | Host-side immutable collections, bounded execution and streams, search and database access |
| `vanta.supply` | Scoped SBOM, signed advisory input, exact match CVE audit, patch planning |
| `vanta.bytecode` | Typed source lowering to VBC 2, deterministic artifact generation |
| `runtime/` | Native C++17 loader, structural verifier, execution engine and bounded parallel kernel |
| `vanta.runtime` | Native VM subprocess orchestration |
| `vanta.__main__` | CLI, typed native adapters, checks and security tool commands |
| `tests/` | Executable unit and integration tests |
| `docs/` | Architecture, threat boundaries and next-phase plan |

## Production safety boundary

Do not expose this interpreter or its helpers to untrusted internet traffic as
a stand-alone sandbox. Restrict host adapters, deploy behind standard application
security controls, and isolate executable workloads with OS/container network,
resource and filesystem policies. Use approved secret stores, real malware
inspection, independently trusted keys and verified updates. See
`docs/ARCHITECTURE.md` for implemented versus planned features.

## Host integration demo and APIs

```sh
python3 -m examples.host_demo
```

The demo runs an opaque, approved endpoint capability from Vanta source, validates
a same-origin CSRF token, demonstrates fail-closed upload handling without a
scanner, uses a persistent vector and batched stream, authenticates an encrypted
stream, and demonstrates local SQLite idempotency. It does not make a network call.

### Implemented security features (trusted host Python API)

- `CSRFProtection(key, trusted_origin)`: session-bound expiring HMAC tokens and
  origin/Referer/Fetch Metadata verification. Bind this to every state-changing
  cookie-authenticated handler. No full HTTP server or middleware is bundled.
- `NetworkPolicy`, `ServiceRule`, `SecureHttpClient`: named HTTPS routes with
  connection-time public-IP validation, DNS pinning, TLS hostname/SNI verification,
  redirect rejection and bounded response bodies. Tests use mocked networking.
  Internal network access and mTLS are future integrations.
- `CredentialBroker(policy)`: opaque, policy-bound, revocable handles. The
  trusted host currently supplies credential material and the in-process broker
  retains it; this is not an external vault or hardware identity provider.
- `SecureUploads(UploadPolicy(), key, trusted_scanner)`: narrow JSON/CSV
  validation, canonicalization, required scanner callback (before and after
  sanitization), SHA-256 hashes and HMAC attestation. Without a trusted scanner
  it rejects uploads. The parser cannot assert malware absence. PDF, office
  documents, images and archives are intentionally unsupported in v0.1.
- The compiler has selected secret-literal heuristics and rejects direct
  printing/comparison of opaque/untrusted values; this is not comprehensive
  secret detection or end-to-end taint analysis.

### Implemented compute and data features

- `PersistentVector`, `FrozenRecord`: immutable structures; chunk sharing with
  O(n/32) spine copy on update, not a full persistent trie.
- `parallel_map`: bounded pending futures; thread or process backend. Host
  callbacks must be trusted, process callbacks picklable; no distributed/GPU
  scheduler or automatic hard cancellation.
- `sort_bounded`, `binary_search`, `top_k`: stable adaptive sort, leftmost
  binary search and heap-based streaming Top-K. List natives exposed to Vanta:
  `sortInts`, `binarySearch`, `topInts`.
- `batches`, `buffered_stream`, `event_windows`: bounded local pipelines and
  ordered event-time windows, not a distributed streaming engine. Limits are
  mainly item counts rather than complete byte budgets.
- `AEADStream(key)`: real provider-backed AES-256-GCM with derived stream keys,
  authenticated sequence/context and final record; no raw key accessor in the
  public API. Consumers must wait for complete end verification before atomic
  commits; full stream replay prevention, wire framing, KMS and transport
  integration are not provided.
- `SafeDatabase`: trusted host registers static, named parameterized SQLite
  reads/writes. Read result types are verified, reads can stream bounded
  batches, SQLite query VM steps are bounded, and same-database writes can be
  guarded by transactional idempotency. No remote database drivers, schema
  migration system or cross-system exactly-once claims.

### Verified patch staging

`vanta stage-patch --sbom ... --advisories ... --signature ... --public-key ... --wheelhouse ... --output ...`

This command requires an authenticated advisory dataset with exact affected and
fixed versions plus `artifact: {"filename":"...whl","sha256":"..."}` for every
candidate. It verifies the local wheel hash and wheel metadata before returning a
new staged manifest. It refuses unsigned feeds, ambiguous candidates and
non-upgrades. No executable or installed environment changes are made. The next
release must add full dependency resolution and independently isolated install,
rebuild, test and deployment gates.

## CLI return codes

0: success; 1: rejected input / runtime failure; 2: supplied advisory match
(audit command only). Never interpret audit exit 0 as complete absence of
vulnerabilities.
