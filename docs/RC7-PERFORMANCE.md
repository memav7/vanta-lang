# 1.0.0-rc7 performance measurements

These are re-measurements of the RC5 benchmark suite (`benchmarks/rc5_run.py`)
on the 1.0.0-rc7 candidate. They confirm that adding the core conversion
natives caused no regression, and they include the first Rust timings for this
suite. They're **not** the controlled GA benchmark required by
GA-RELEASE-CHECKLIST.md, and they make no general claim that Vanta is faster
than C++, Rust or Java.

## Environment

- Commit `5b804cf` (`VVM 1.0.0-rc7 (VANTA-BC 3; reads VBC 2/3)`), measured on Intel(R) Xeon(R) Processor @ 2.10GHz, 4 logical
  CPUs, Linux-6.18.44-fc-v5796-x86_64-with-glibc2.39. This is a shared cloud VM: background load and
  tail latency aren't controlled.
- c++ (Ubuntu 13.3.0-6ubuntu2~24.04.2) 13.3.0; rustc 1.100.1 (20ddd0171 2026-11-25); Python 3.13.18.
- RC2 baseline: commit `5d71357` ("Publish Vanta 1.0 RC2 source"), because
  this checkout has no `v1.0.0-rc2` tag.
- Every engine's output was checked against an independent reference on every
  run, and the expected-output SHA-256 is recorded. Each workload was warmed
  once, then measured 93 times (3 shuffled batches of 31).

## Cold process execution

This is the wall-clock time of a fresh process, so it includes process
startup, source loading and type checking (interpreter), bytecode loading and
verification (VVM), and executable start-up (AOT, C++, Rust). Compilation is
excluded. The RC5 column was measured on a different host (AMD EPYC 9V74) and
is shown only for direction.

| Workload | Engine | Median ms | p95 ms | p99 ms | Peak RSS median MiB | RC5 published median ms |
|---|---|---:|---:|---:|---:|---:|
| Integer recurrence (20,000) | Interpreter (AST) | 255.88 | 375.80 | 425.13 | 28.3 | 327.69 |
| Integer recurrence (20,000) | VVM | 12.63 | 15.14 | 16.65 | 4.2 | 13.85 |
| Integer recurrence (20,000) | AOT | 2.10 | 2.47 | 3.79 | 3.6 | 2.16 |
| Integer recurrence (20,000) | C++ | 2.04 | 2.51 | 3.43 | 3.6 | 2.07 |
| Integer recurrence (20,000) | Rust | 1.55 | 1.87 | 2.48 | 2.2 | n/a |
| Sort, search, top-K (2,048) | Interpreter (AST) | 130.54 | 190.35 | 196.06 | 30.3 | 171.32 |
| Sort, search, top-K (2,048) | VVM | 3.57 | 4.26 | 4.54 | 4.6 | 4.11 |
| Sort, search, top-K (2,048) | AOT | 2.05 | 2.41 | 2.67 | 3.7 | 2.26 |
| Sort, search, top-K (2,048) | C++ | 2.03 | 2.43 | 2.59 | 3.6 | 2.14 |
| Sort, search, top-K (2,048) | Rust | 1.55 | 1.85 | 3.78 | 2.2 | n/a |
| Parallel squares (2,048) | Interpreter (AST) | 145.73 | 193.78 | 203.11 | 30.3 | 157.99 |
| Parallel squares (2,048) | VVM | 4.57 | 5.32 | 7.43 | 4.6 | 4.89 |
| Parallel squares (2,048) | AOT | 1.97 | 2.37 | 2.54 | 3.7 | 1.85 |
| Parallel squares (2,048) | C++ | 2.44 | 2.87 | 3.35 | 4.0 | 2.37 |
| Parallel squares (2,048) | Rust | 2.08 | 2.61 | 3.81 | 2.2 | n/a |

- The AOT backend is within 0.06 ms of C++ on the integer and sort
  workloads, and 0.47 ms faster on the parallel workload, where it's the
  fastest engine.
- Rust is about 0.5 ms faster than C++ and AOT on the integer and sort
  workloads and has the smallest RSS. At these sizes most of the gap is
  process start-up.
- The verified VVM is 1.8 to 6.2 times slower than C++, the cost of checking
  every instruction. It's 20 to 37 times faster than the source interpreter.
- Medians are at or below the RC5 published values, except for parallel
  AOT (+0.12 ms) and C++ (+0.07 ms). The RC5 values come from a different
  host, so this shows no visible regression rather than a measured
  improvement.

## Native VPK1 packed serialization

This is the RC2 vs current encoder, with 1,000,000 values per width, `-O3
-march=native`, and each round trip validated (exact equality, shared owner
and an independent wire length and CRC32 check). Times are in milliseconds.

| bytes / integer | RC2 pack | rc7 pack | Median speedup | RC2 p99 | rc7 p99 | RC5 published speedup |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 1.675 | 1.084 | 1.55x | 2.782 | 1.696 | 1.92x |
| 2 | 2.344 | 1.598 | 1.47x | 3.758 | 3.596 | 1.66x |
| 4 | 6.247 | 2.738 | 2.28x | 8.893 | 5.523 | 1.48x |
| 8 | 11.732 | 7.431 | 1.58x | 16.939 | 12.793 | 1.39x |

The RC5 encoder speedup still holds at every width, and in this run current
p99 latency is also lower than RC2 at every width. Decode times are close to
RC2, as expected, because RC5 optimized only the encoder. The cross-engine run
also repeats the pack comparison without `-march=native`; those numbers are in
`rc7-results.json`.

## Raw data and reproduction

- `benchmarks/rc7-results.json`: cold execution and portable-flag pack
  comparison (`--require-rust`).
- `benchmarks/rc7-pack-results.json`: `-march=native` pack comparison.

```sh
make runtime
python3 benchmarks/rc5_run.py --pack-only --rounds 31 --batches 3 --native-cpu \
  --baseline-ref 5d71357 --output benchmarks/rc7-pack-results.json
python3 benchmarks/rc5_run.py --rounds 31 --batches 3 --require-rust \
  --baseline-ref 5d71357 --output benchmarks/rc7-results.json
```

## Still not covered

- A controlled benchmark on dedicated hardware, with tail latency and RSS
  under load.
- Java comparisons. The harness has no Java workloads yet.
- In-process throughput, as opposed to cold process latency.
