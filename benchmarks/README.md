# Vanta vs native Rust/C++ benchmark kit

This suite runs identical deterministic workloads across the Vanta 0.2 source
interpreter, standalone VVM, optimized native Rust, and optimized native C++.
The Rust reference source is included but **was not compiled or timed in the
authoring environment** because no rustc or Cargo was available. The accompanying
results.json includes real measured Python/VVM/C++ timings, not Rust estimates.

## Run on your machine

From the extracted Vanta project root:

    python3 --version
    rustc --version
    make runtime
    python3 benchmarks/compare.py --require-rust --rounds 11 --output benchmarks/local-results.json

Rust uses no external crates. The harness invokes rustc --edition=2021 -C
opt-level=3. C++ uses -std=c++17 -O3 -DNDEBUG -pthread. The VVM itself uses the
project Makefile's -O2 unless overridden; for a consistent optimized VM build,
optionally run make clean followed by
make runtime CXXFLAGS="-std=c++17 -O3 -DNDEBUG -Wall -Wextra -pthread".
These are build instructions, not macOS test evidence. The VM requires a C++17
library with floating point from_chars/to_chars support.

## Workloads and timing

- Integer recurrence: 20,000 iterations, deterministic 32-bit LCG state and
  accumulated checksum.
- Sort, exact search and Top-K: 2,048 signed integer values, result positions
  and the five largest values verified.
- Parallel integer square: 2,048 signed integer values, four native workers
  including the caller, output checksum and boundary values verified. AST
  fallback is sequential.

A separate Python oracle verifies each stdout byte-for-byte. Each workload is
warmed once; 11 measured runs interleave engines in reproducibly shuffled
order. Medians are process wall-clock latency, including process creation,
Python source loading/type checking (AST), bytecode loading/verification (VVM)
and executable initialization (Rust/C++). VVM bytecode and native binaries are
compiled before timed execution. Compile time is recorded separately.

Vanta source embeds a deterministic precomputed vector because the current
language has no native dynamically generated vector. Native references
generate that same vector at execution time. Native references also operate
on bounded known test data without the full VVM per-instruction checking
cost. The benchmark is an end-to-end comparison of current implementation
paths, not an isolated equal-overhead algorithm microbenchmark or a p99/RSS/
server-throughput claim. The C++ results are not a substitute for Rust results.

To perform a new benchmark against Rust, use --require-rust. If rustc is absent,
the harness exits explicitly instead of silently making up values.

## Vanta 0.5

See docs/V05-PERFORMANCE.md for four new benchmark workloads and commands:
immutable-list AOT process time and RSS, packed reductions, scratch arenas,
compressed page storage and incremental gzip. Raw results have v05- prefixes.
The AOT process benchmark runs the exact same Vanta source on extracted v0.4
and v0.5. It uses the available native C++ and optional Rust compiler; absence
of rustc is explicitly recorded.

## Vanta 0.6

See docs/V06-PERFORMANCE.md. Four new reproducible benchmarks compare exact
v0.5/v0.6 AOT processes, VVM cell sizes and retained arrays, native columnar
computation against C++ controls, and libzstd vs zlib on two input types.
Raw measurements are in v06-* results. Prior reports remain historical.

## Vanta 1.0.0-rc7

See docs/RC7-PERFORMANCE.md. The RC5 harness (`rc5_run.py`) was re-run on the
rc7 candidate with `--require-rust`, so this is the first run with real Rust
timings alongside the interpreter, VVM, AOT and C++. The raw results are
`rc7-results.json` and `rc7-pack-results.json`. They come from a shared cloud
VM and are not the controlled GA benchmark.

## Java (for the controlled GA benchmark)

`rc5_run.py` now also times a Java reference, `NativeReference.java`, on the
same three cold-process workloads (integer loop, sort, parallel squares). It
uses only the standard library and prints exactly the same output as the C++
and Rust references and the Python oracle; the harness rejects any mismatch.
Pass `--require-java` to fail when `javac` or `java` is missing. When Java is
measured, the harness removes `JAVA_TOOL_OPTIONS`, `_JAVA_OPTIONS` and
`JDK_JAVA_OPTIONS` from the environment of every timed process, so injected
JVM flags don't skew results, and records which were removed. Every engine reports median, p95 and p99 wall
time and peak RSS.

These are cold-process timings: for Java they are dominated by JVM startup
and JIT warm-up (about 38 ms and 39 MiB in a 3-sample smoke test on a shared
VM, against about 2 ms for C++, Rust and Vanta AOT). That matches how Vanta
programs are run here, but it says nothing about steady-state Java
throughput, which needs an in-process benchmark such as JMH.

For the GA benchmark, run on a dedicated, otherwise idle machine with
frequency scaling fixed, and record the machine in the results:

    make runtime
    python3 benchmarks/rc5_run.py --require-rust --require-java \
        --baseline-ref v1.0.0-rc2 --output benchmarks/ga-results.json
