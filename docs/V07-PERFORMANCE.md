# Vanta 0.7 — vector computation, databases and authenticated transport

## Scope
- Explicit AVX-512 and AVX2 runtime dispatch (CPU/OS support), guarded ARM NEON implementation, scalar fallback. Exact checked packed integer dot, sum, squares and adaptive-width vector add; no expanded int64 array on the direct path. Both source interpreter and VVM expose common ops; source scalar. AOT also exposes packedParallelDot and uses a reusable bounded pool; source has a serial equivalent. Parallel packed dot has no VVM operation yet. General SIMD floats, lane masks and arbitrary vector API are future work.
- AST/VVM/AOT example checks common vector operations including packedSumWhere.
- SQL registry supports verified SQLite, optional PostgreSQL, MySQL/MariaDB, StarRocks, ClickHouse, DuckDB, SQL Server, Oracle, Databricks; optional custom trusted DB-API factories. Optional Redis and MongoDB restricted reads via a host registry. These are interfaces relying on vendor libraries, not implemented proprietary wire protocols.
- Named readonly source-interpreter database reads with registered schemas, bounded result bytes/rows, prepared/bound parameters, operator configuration referencing VANTA_* environment names rather than embedding passwords. Native VM/AOT do not accept this manifest. Host APIs can register named transactions where supported. Database system privileges, egress, TLS identity/CA, statement enforcement and driver buffering require deployment validation. Only SQLite real integration verified; remote drivers/servers unavailable; mocks test contracts not network security. Cassandra/DynamoDB and other known databases require future adapters.
- C++ host OpenSSL TLS 1.3 memory-BIO transport with explicit queues, verified identity/CA, no 0-RTT, bounded backpressure, tamper/truncation checks. Not a socket-based network server, mTLS stack, application-layer streaming cipher or fully integrated VVM capability. Internal OpenSSL allocations outside logical queue accounting. No TLS benchmark against a real wire connection.

## Benchmark: 1 million values
GCC 14.2.0 with -O3 -march=native -DNDEBUG. The environment exposes AVX-512. Native benchmarks use shuffled repeated medians (SIMD 31 samples, parallel 21), identical checksums on compared paths. No use of timing to change result semantics. Different benchmarks use different input seeds; compare within each row. Linux RSS in separate processes measured in KiB. No Rust compiler installed; no Rust comparison. Benchmark is microkernel-specific; no claim of universal advantage vs C++.

| Workload | Reference ms | Vanta 0.7 ms | Speedup |
|---|---:|---:|---:|
| int16 dot, portable compiler auto-vectorized packed | 0.233632 | 0.091859 | 2.54x |
| int16 dot, optimized C++ resident narrow vector | 0.177898 | 0.091859 | 1.94x |
| int16 dot, strict scalar packed | 1.522417 | 0.091859 | 16.57x |
| int16 sum, portable packed | 0.130677 | 0.041643 | 3.14x |
| int16 sum of squares, portable packed | 0.140382 | 0.055494 | 2.53x |
| int16 add, unpack/int64/add/repack with CRC | 5.447949 | 1.955880 | 2.79x |
| int8 add, identical materialized reference strategy | 8.948010 | 1.284087 | 6.97x |
| int16 dot, serial SIMD vs reusable 4-worker path | 0.054032 | 0.049024 | 1.10x |

Peak RSS direct packed dot 5,532 KiB vs unpacked int64 dot 21,136 KiB (73.8% lower; includes input creation). Inputs: 4,000,032 bytes of validated int16 framing vs 16,000,000 raw int64 bytes; no SIMD intermediate payload. Different memory strategy, not identical memory representation. AVX-512 and scalar dispatch executed; ARM NEON path not executed on real ARM in this environment. AVX2 test coverage as in native suite. Timing is hardware-dependent.

TLS loopback BIO benchmark: 16 MiB authenticated transfer in 13.395 ms median, 1,194.5 MiB/s, 1.139 ms median handshake; 9 trials after 2 warmups, OpenSSL 3.5.10. No TCP or network latency, encrypted data wire overhead 22,528 bytes.

Raw logs: benchmarks/v07-simd-results.txt, benchmarks/v07-parallel-results.txt, benchmarks/v07-tls-results.txt.

## How to reproduce
```sh
make test
python3 -m vanta run examples/v07_simd.vanta
python3 -m vanta run examples/v07_simd.vanta --engine vm
python3 -m vanta aot examples/v07_simd.vanta -o build/vector --native-cpu
build/vector
# x86 native runner; choose target intentionally on other architectures
g++ -std=c++17 -O3 -march=native -DNDEBUG benchmarks/simd.cpp -lz -o build/simd
build/simd
build/simd packed
build/simd materialized
g++ -std=c++17 -O3 -march=native -DNDEBUG -pthread benchmarks/parallel_packed.cpp -lz -o build/parallel
build/parallel
g++ -std=c++17 -O3 -march=native -DNDEBUG benchmarks/tls_transport.cpp -lssl -lcrypto -o build/tls
build/tls
```
Full native test build needs development headers and libraries for zlib, Zstandard and OpenSSL, C++17 and Python 3.11+. Verify on intended target rather than assuming ABI portability.
