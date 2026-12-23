# Vanta 0.3 performance-first AOT prototype

This release prioritizes an AOT backend ahead of the earlier general-purpose
runtime roadmap. The original AST interpreter and C++ VVM 0.2 remain intact.
The new AOT path lowers a statically checked language subset to C++17 and
invokes a trusted local compiler with -O3 -flto -pthread; --native-cpu optionally
adds -march=native. This is native machine-code ahead-of-time compilation via
C++, not a custom LLVM backend or a guarantee of being faster than C++.

## Build and run

    python3 -m vanta aot examples/hello.vanta -o build/hello-aot
    build/hello-aot
    python3 -m vanta aot examples/fused_reduction.vanta -o build/fused --native-cpu
    build/fused 1 -2 3
    python3 -m vanta aot examples/hello.vanta -o build/hello.cpp --emit-cpp
    make test

Int, Bool, String, Unit and List[Int] only. AOT-specific capabilities argInt,
argInts and sumSquares are deliberately unavailable in VVM 0.2; do not
confuse AOT subset coverage with all Vanta source features. Native compilation
preserves checked signed arithmetic, bounds, short-circuit and argument
evaluation order, and has fuel, depth, output, list and string bounds. It does
not offer exact memory accounting, bytecode verification, native remote I/O,
opaque data facilities or OS sandboxing. Host tooling must be trusted and
process-level restrictions applied for untrusted execution. Mac toolchain
compatibility not verified.

## Fused range-proven reduction

sumSquares(List[Int]) is a general checked reduction, not a hardcoded benchmark.
It uses a single memory pass:

1. Track the largest unsigned magnitude, avoiding INT64_MIN negation overflow.
2. Accumulate squares modulo 2^64 using defined unsigned arithmetic.
3. Return the candidate only if the integer proof maxMagnitude² * count <=
   INT64_MAX holds, computed with division to avoid intermediate overflow.
4. Otherwise fall back to checked multiplication and addition in order.

Since squares are nonnegative, the proof establishes that every product and
the total are representable in signed 64-bit arithmetic. It never accepts a
wrapped candidate merely because it is small. The optimizer can vectorize
the proof and speculative accumulation. No runtime overflow check is dropped
unless the global proof warrants the fast path.

Tests cover negative limits, overflow of a single square, overflow of sum,
fallback with a valid result, empty input, and deterministic randomized cases.

## Benchmarks

    g++ -std=c++17 -O3 -march=native -flto -DNDEBUG -pthread \
      benchmarks/kernel_compare.cpp -o build/kernel-benchmark
    build/kernel-benchmark 100000 500
    python3 benchmarks/aot_process.py

The first compares five noinline native C++-compiled functions on the same
runtime-generated 100,000-element vector, with one caller-owned input element
changed per iteration to prevent trivial repeated-work elimination. Each sample
performs 500 repetitions and verifies matching checksums. The seven samples
are interleaved. The measured time includes the kernel's bounds/fuel checks
for Vanta, not process startup. Data is warm/cache-resident. All functions use
the same compiler flags; the last control implements the same algorithm in
handwritten C++ and should be considered equivalent rather than a winner by
small, overlapping sample differences. No universal claim against C++.

The second compares end-to-end native executable process elapsed time for
the same 200,000-iteration recurrence with runtime-provided seed/count. C++
uses a 32-bit wrapping recurrence, whereas Vanta checks its signed Int math.
The C++ reference is compiled with -O3 -flto -march=native; Vanta uses the same
optimization settings. Rust is unavailable in this environment and has not
been measured. See kernel-results.txt and aot-process-results.json in benchmarks.
