# Vanta 0.5: native memory and execution benchmarks

Historical release record; v0.6 now implements compact VVM values and additional AOT operations.

## Runtime changes

AOT List[Int] is now a private shared_ptr<const vector<int64_t>> handle.
Creating aliases, function arguments and loop snapshots shares a backing
allocation; there is no mutable language-level list access. Assignment replaces a
handle. Sort necessarily copies its input; top-K uses partial_sort_copy and
allocates only the requested output size. Shared ownership costs a reference
count and allocation metadata, so small or exclusively owned lists need not
benefit. This is not a tracing/region collector for all objects.

Packed reduction kernels validate view extent once. Narrow signed integer
widths permit bounds-proven direct addition/square operations with no expanded
int64 array or per-element allocation. Widths which can overflow use checked
operations; overflow before later cancellation is rejected. GCC generated SIMD
instructions on the benchmark host with -march=native. This is compiler
auto-vectorization, not a portable explicit SIMD ISA requirement.

The PagedPacked native representation shares a private immutable page store
and lock-protected LRU cache. Pages are individually gzipped only if actual
allocated compressed capacity is smaller than raw; on random access a single
page is inflated and checked. Cache capacity counts allocated payload bytes;
metadata, in-flight reader references, zlib workspace, allocator overhead and
the original input (if retained by its owner) are not included. Read paths with
cache misses can be much slower than hot uncompressed storage.

Language operations source/AOT: packedSum(p), packedSumSquares(p),
packPages(p, pageBytes, cacheBytes, gzipLevel), pagedCount(p), pagedAt(p,i).
pageBytes 4 KiB to 1 MiB, a multiple of integer width; cacheBytes 0 to
16 MiB; gzipLevel 0 through 9. Opaque values cannot be directly printed.
The separate portable bytecode VM has not acquired these types.

Native host APIs: vd::GzipStream(decode, callback, maxInput, maxOutput, level),
push(Bytes), finish(); callback receives a borrowed output chunk that expires
on return. Input and output are capped at 16 MiB, invalid or truncated member
and extra trailing data fail. Decoder may emit data before validating gzip
footer; stage effects until finish succeeds; gzip CRC is not authentication.
Avoid compression of secrets mixed with attacker-controlled data where
compressed length is observable. Streams and scratch arenas are not
thread-safe. ScratchArena uses at most 64 MiB of bounded backing storage and
never falls back to heap; scope PMR objects so they die before rollback.
Arena reset does not zeroize. No global memory quota, sweeping GC, string
interning, MMAP or general zero-copy networking is implemented in AOT.

## Hardware and method

Linux x86_64 virtualized AMD EPYC 9V74, GCC 14.2.0, optimized C++17 with
-O3 -DNDEBUG -march=native (AOT additionally -flto). All results are measured
on this environment, not estimated. Each workload has a verified checksum
or output. Medians are workload-specific, not server p99 or broad language
rankings; host contention may affect results. MB is decimal, KiB binary.

### AOT execution and memory: same Vanta program and v0.4 archive

50,000 signed integers parsed from CLI arguments; immutable list snapshots
through recursive depth 70, eight walks; output 882784. Nine shuffled rounds,
both versions compiled before measurement. C++ uses borrowed const vector
instead of reference-counted owning snapshot; Rust borrowed slice control
is included but rustc was unavailable.

| Engine | Median wall time ms | Median wait4 peak RSS bytes |
| --- | ---: | ---: |
| Vanta 0.4 AOT | 222.217 | 59113472 |
| Vanta 0.5 AOT | 15.697 | 19824640 |
| Optimized C++ borrowed vector | 16.611 | 19795968 |

14.2x faster than v0.4, ~66% lower reported peak RSS. Process timings include
spawn, arg parsing and output. Linux wait4 high-water RSS can include pre-exec
launcher memory; the ~20 MB result is not an isolated runtime heap measurement.
The small C++/Vanta timing difference should not be construed as a win;
the optimization approaches borrowed C++ performance on this workload.
This test ran on the v0.5 list implementation before adding page adapters,
which are not used by the benchmark. The original v0.4 release is required to
re-run the exact baseline.

### Direct packed reductions (1,000,000 signed int16 values, 15 trials)

| Operation | v0.4 expand + equivalent checked C++ reduction ms | v0.5 direct packed ms | already-resident C++ int64 ms |
|---|---:|---:|---:|
| sum | 0.773564 | 0.151768 | 0.118308 |
| sumSquares | 0.691760 | 0.185439 | 0.157998 |

5.10x / 3.73x faster than expanding each time. Resident C++ arrays were
faster in this run, but require 8 MB instead of a 2,000,016-byte packed wire.
Packed path allocates no expanded payload. In separate processes for
sumSquares, native getrusage peak RSS was 3,472 KiB vs 11,408 KiB, 69.6%
lower. Baseline here uses the v0.4 unpack algorithm, not historical process
latency. Data creation excluded from time; RSS includes setup.

### Arena allocation (250,000 variable-sized binary rows, 9 trials)

| Native allocator | Median ms | Peak RSS bytes |
|---|---:|---:|
| Ordinary per-row heap | 23.8341 | 20258816 |
| C++ standard bounded monotonic PMR arena | 11.0731 | 16646144 |
| Vanta bounded scratch arena | 10.8486 | 16515072 |

2.20x faster, 18.5% lower RSS vs heap. Essentially comparable to standard
C++ monotonic arena. 250,001 allocation requests per batch, one reused
arena backing allocation. Includes per-batch construction, fill, scan and
destruction; arena backing storage reserved before timed loops. Host-only.

### Native compressed pages and gzip (1 million cyclic int16 values)

64 KiB page and 64 KiB cache. Full eager inflated buffer capacity 2,097,152
bytes + 17,408-byte gzip buffer; paged store 69,051 bytes allocated compressed
capacity + 65,536-byte hot cache (94% lower combined payload capacity, not RSS).
Whole-array GZIP retains less cold storage than page framing. Repetitive
patterns intentionally represent compressible data; raw fallback bounds growth.

| Workload | v0.4 eager ms | v0.5 page/stream ms |
|---|---:|---:|
| Cold 2,000 locality-heavy lookups | 1.515600 | 0.062965 |
| Warm 2,000 locality-heavy lookups | 0.005358 | 0.033059 |
| Cold 128 dispersed lookups | 1.658274 | 4.596224 |
| Cold full scan sum | 2.644638 | 1.511644 |
| GZIP decode and CRC | 1.598805 | 1.220245 |

Paged lookup ~24x faster than full cold inflate for localized reads, ~6x
slower than warm packed array, ~2.8x slower dispersed cold reads. Full scan
v0.4 includes materialization, v0.5 direct page scan. Streaming GZIP uses 64
KiB output chunk rather than materializing the complete output (zlib state
and input buffer are additional memory).

## Reproduce

```sh
make test
mkdir -p build
python3 benchmarks/v05_execution.py --v04-root /path/to/extracted/vanta-v0.4
g++ -std=c++17 -O3 -DNDEBUG -march=native benchmarks/packed_kernels.cpp -lz -o build/packed-kernels
build/packed-kernels
build/packed-kernels packed
build/packed-kernels materialized
g++ -std=c++17 -O3 -DNDEBUG -march=native benchmarks/memory_arena.cpp -o build/memory-arena
build/memory-arena heap
build/memory-arena std-arena
build/memory-arena arena
g++ -std=c++17 -O3 -DNDEBUG -march=native -pthread benchmarks/paged_native.cpp -lz -o build/paged-native
build/paged-native
```

Raw v05-* results accompany source. Prior benchmark reports are historical.
The old kernel_compare.cpp now labels freeze + fused cost explicitly when
converting its mutable host vector into an immutable v0.5 value. Its previous
kernel-results.txt remains the v0.3 historical result. Linux build verified;
macOS needs a compatible toolchain and zlib and has not been tested.
