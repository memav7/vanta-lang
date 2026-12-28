# Vanta usage patterns

All commands assume a checkout of this repository. The implementation is an
embedded, checked compute DSL with a trusted host SDK rather than a general
purpose language or stand-alone web framework.

## Install and build

Linux: install Make, g++, Python 3.11+, zlib1g-dev, libzstd-dev, libssl-dev.
macOS: install command-line tools and Homebrew zstd and openssl@3; actual
cross-platform acceptance remains a GA gate.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[crypto,compression,inventory,db-mongodb]'
make runtime embed
make test portability-regression
```

On macOS use `bash ci/verify.sh` for Homebrew include/link configuration.

## Learn the language

Work through [`examples/tour`](../examples/tour) in order, using
[LANGUAGE.md](LANGUAGE.md) as the reference. Each tour program has a
`.expected` output, and `make tour` checks it on every engine. For a
prebuilt toolchain without a checkout, see
[DEVELOPER-PREVIEW.md](DEVELOPER-PREVIEW.md).

## Choose the right engine

| Need | Engine | Example |
|---|---|---|
| Rapid source evaluation | Python AST | `python -m vanta run examples/hello.vanta` |
| Verified bytecode | Native VM | `python -m vanta run examples/hello.vanta --engine vm` |
| Native compute | AOT checked subset | `python -m vanta aot examples/hello.vanta -o build/hello` |
| Repeated policy invocation | Prepared C/Python/C++ SDK | `python -m examples.embed_python` |
| Trusted database or HTTP host adapter | AST + explicit trusted native integration | `python -m examples.host_demo` |
| Resource-limited subprocess | POSIX isolation launcher | See the isolated execution snippet below |

```sh
python -m vanta check examples/hello.vanta
python -m vanta compile examples/hello.vanta -o build/hello.vbc
runtime/build/vvm verify build/hello.vbc
runtime/build/vvm run build/hello.vbc
python -m vanta aot examples/hello.vanta -o build/hello
./build/hello
```

## Records, enums, generics and error handling

```sh
python -m vanta run examples/v10_structured.vanta
python -m vanta run examples/v10_structured.vanta --engine vm
python -m vanta aot examples/v10_structured.vanta -o build/structured
./build/structured
```

The sample demonstrates nested records, typed enum payloads, scalar generic
specialization, Result matching and early error propagation. Fatal runtime
faults cannot be caught. Collections and record nesting remain bounded.

## Modules and developer tools

```sh
python -m vanta fmt examples/hello.vanta
python -m vanta repl
python -m vanta test examples/v08_tests.vanta
```

Local module examples are in examples/v08_modules. Import paths are limited
to the project root and bounded; arbitrary package resolution is not provided.

## Reusable policy embedding

```python
from vanta.embed import Program, Limits

source = """
fn calculate(a: Int, b: Int) -> Int { return a+b; }
fn main() {}
"""
with Program.compile(source) as module:
    for value in (30, 40, 50):
        result = module.invoke("calculate", value, 12, limits=Limits(steps=1000))
        print(result.value)
```

Prepared state is shared; each invocation has fresh execution state and budgets.
See docs/EMBEDDING.md, examples/embed_cpp.cpp and runtime/embed.h for C/C++.

## Isolated execution

```python
from vanta.bytecode import compile_source
from vanta.isolation import run_isolated

bytecode = compile_source("fn main(){print(42);}").encode("ascii")
result = run_isolated(bytecode, timeout=2, process_mib=256, steps=1000)
print(result.stdout)
```

Use external OS/container filesystem, egress and access controls. The launcher
does not itself enforce these policies.

## Security, secrets, uploads and client/server communication

```sh
python -m examples.host_demo
```

This offline host demonstration covers:
- session-bound CSRF tokens and same-origin verification;
- approved named routes (SSRF capability, pinned HTTPS client in host API);
- fail-closed JSON/CSV uploads without a trusted scanner;
- randomized ephemeral demo keys rather than embedded secrets;
- authenticated streaming encryption, local SQLite idempotency, batching
  and persistent vectors.

For real integrations register narrowly scoped host capabilities, obtain
credentials through an operator-approved broker/provider, configure TLS and
egress controls and require a trusted scanner before and after sanitization.
Do not substitute a mock CLEAN verdict in production. No standalone HTTP
server, general file sanitization or end-to-end automatic CSRF middleware
is provided by the language runtime. See README Security section and
runtime/tls_transport.hpp for native TLS host primitives.

## Database and streaming workloads

- SQLite named typed reads/writes and idempotency: examples/host_demo.py.
- Host-approved SQL adapters: tests/test_database_v7.py and README named
  database capability example; install only the vendor adapter you need.
- source-only DB manifest bridge: tests/test_db_bridge_v7.py.
- Redis and MongoDB restricted reads: tests/test_nosql_v7.py.
- Local bounded stream/batching, encryption and immutable vectors:
  examples/host_demo.py and tests/test_compute.py.

Driver-specific live integration, permissions, certificate trust, pooling
and backpressure must be validated by the operator. Do not keep real endpoints,
credentials, customer records or manifests in the repository.

## Compact data, compression, vector and parallel workloads

```sh
python -m vanta run examples/compact_data.vanta
python -m vanta run examples/v06_columnar.vanta --engine vm
python -m vanta run examples/v07_simd.vanta --engine vm
python -m vanta run examples/native_parallel.vanta --engine vm
python -m vanta aot examples/v07_simd.vanta -o build/simd
./build/simd
```

See docs/COMPACT-DATA.md, runtime/fast_codec.hpp, runtime/paged_data.hpp,
runtime/simd.hpp and benchmark sources for explicit bounds, non-Unicode
byte encodings, gzip/Zstd, packed layout, SIMD selection, search and sorting.

## SBOM, advisory matching and patch staging

```sh
python -m vanta sbom --root . --output build/vanta.sbom.cdx.json
python -m vanta audit --sbom examples/synthetic-sbom.json --advisories examples/synthetic-advisories.json --allow-unsigned
python -m vanta patch --sbom examples/synthetic-sbom.json --advisories examples/synthetic-advisories.json --allow-unsigned
```

The synthetic audit intentionally exits with status 2. Do not use unsigned
example data to make production decisions. Verify signed and current
advisory feeds, resolve the entire dependency graph and use independent
deployment gates. Use `stage-patch` with a signed feed, trusted public key
and locally authorized wheel hashes for staging only. No automatic installs
or deployments are done.

## Benchmarks and release evidence

See docs/V10-RELEASE.md and docs/V10-RC2-VERIFICATION.txt for verified
release-candidate measurements. benchmarks/ contains historical comparison
harnesses; run with equivalent algorithms, compiler flags, warmups and output
checksums. Do not generalize microbenchmarks into across-language claims.
