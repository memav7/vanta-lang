# Vanta 0.6.0 runtime and execution report

## Implemented

AOT immutable parameters borrow const references where safe. Immutable named
aliases borrow within their lexical lifetime; mutable sources still snapshot
by value. Function returns are owning values, not borrowed references.
The source language has no closures or mutation of List/Bytes/Packed values.
AOT String now uses 23 bytes inline or a shared immutable string owner. On
this ABI Text is 32 bytes, equal to std::string's cell size; this saves
copies for shared long strings, not 66% on every string object.

AOT recognizes only a single assignment in a List[Int] loop of the forms
`acc=acc+x` and `acc=acc+x*x`. It emits checked reduction helpers; the square
helper uses a range proof to enable vector-friendly arithmetic and falls back
to checked input-order operations if the proof fails. Negative initial sums
use the checked path; no cancellation after an overflowing intermediate is
accepted. AOT charges the same two fuel units per iteration in advance
rather than incrementally; either budget failure or overflow rejects the
computation, though which rejection happens first can differ. Other loops,
function calls, print and short circuit behavior are unchanged. This is
narrow lexical borrow analysis and pattern-based optimization, not general
escape analysis, SSA, global stack allocation or arbitrary loop fusion.

VBC 2 supports v0.5 compact opaque values and all 24 compact operations:
strict bytes/text encoding, pack/deserialize/access/reduce, bounded gzip,
and adaptive pages. Variant-tagged VM cells reduce ABI memory footprint.
VVM's cumulative allocation budget is an estimate, not exact process RSS;
page access conservatively precharges a cache miss even on a cache hit.
Opaque values cannot be printed or compared. Existing VBC 2 grammar and
legacy programs are supported; an old VM does not know the new natives.
The VM is not an OS sandbox. AOT does not enforce a global memory cap.

Native columnar range filter+sum/count and dense group sum consume packed
columns directly, validate shape/width and use checked wide signed additions.
Group count is limited to 4096, input up to 1M rows. VCL1 frames contain a
12-byte length header and two VPK1 frames: validated decode retains immutable
input backing; encoder streams three byte spans to a synchronous sink. The
sink must copy if it keeps bytes after the call. CRC protects accidental
damage, not hostile alteration. No network socket or TLS stack is supplied.

Zstandard compression via vetted libzstd: levels 1..9, 16 MiB input/output
limits, known size frame, standard magic, no dictionaries, window <=16 MiB,
no trailing or concatenated frames, reject truncation and declared/output
mismatch. Generated frames have checksums; external known nonempty frames
without optional checksum are accepted, and empty frames are restricted to
one canonical checksummed frame. Python source uses optional zstandard and
checks advertised size/window before invoking provider. GZIP remains
supported. Compression is not encryption and must not mix secrets and
attacker-controlled data where lengths are observable.

## Supported API by engine

| Feature | AST interpreter | Native AOT | Verified VVM |
|---|---|---|---|
| v0.5 compact/packed/page/GZIP APIs | yes | yes | yes |
| packedSumWhere(keys, values, lo, hi) | yes | yes | not yet |
| zstdCompress(Bytes,level), zstdDecompress(Bytes,cap) | optional Python zstandard | optional libzstd | not yet |
| ColumnBatch VCL1 and grouped sum | host C++ only | host C++ API | not yet |
| Implicit checked loop lowering, borrow analysis and inline/shared text | no | yes | no |
| Compact 24-byte tagged value cells (this ABI) | no | no | yes |

The v0.1 Python trusted-host SafeDatabase and authenticated streaming
prototype remain available. Native DB connectors, native network transports,
TLS integration, cache-aware parallel scheduling, LZ4 (development headers
unavailable on this host), broader optimizer/heap/GC changes and live
auto-patching remain future work. Source inventory and offline signed
remediation planning are retained. This release is experimental and is not
a validated production sandbox or security certification.

## Benchmark conditions

Linux x86_64 virtualized AMD EPYC 9V74, G++ 14.2.0, nine shuffled medians
for native process benchmarks, same deterministic input and checked output.
The v0.5 comparisons use the exact preceding release archive. AOT process
binaries compiled -O3 -flto -march=native; VVM both built -O2 -DNDEBUG.
A small native fork/wait4 launcher reports wall time and per-child peak
RSS (not a Python launcher's high-water mark). Codec and columnar kernels
are optimized -O3 -march=native -DNDEBUG, measured in-process; separate
RSS modes report peak process high water. No claim of production p99,
universal language speed, or performance independent of data/hardware.

### AOT process, unchanged Vanta source

| workload | v0.5 median | v0.6 median | v0.5 RSS bytes | v0.6 RSS bytes |
|---|---:|---:|---:|---:|
| 90K signed integers, 45 square-sum passes (4.05M elements) | 22.168424 ms | 16.693772 ms | 3407872 | 3407872 |
| 512 KiB string, 70 recursive snapshots, 8 traversals | 281.396442 ms | 2.505101 ms | 76627968 | 2359296 |

Automatic reduction ~1.33x including parsing and spawn. The selected long
string snapshot workload intentionally demonstrates redundant copy removal:
~112x faster and ~96.9% lower reported peak RSS, not representative of all
strings. Text built within process with doubling; UTF-8 length and equality
checked. Both checksums exact. Raw v06-execution-results.json.

### VVM runtime compact cells

Exact same bytecode artifact retains 200 independent sorted arrays, each
4,000 signed Ints; checksum -189443789.

| | v0.5 | v0.6 |
|---|---:|---:|
| sizeof Value | 72 B | 24 B |
| median elapsed | 70.942 ms | 69.7058 ms |
| median peak RSS | 61472768 B | 22069248 B |

Cell size -66.7%; actual peak RSS -64.1%; latency effectively comparable.
ABI size is platform-specific, and referenced payloads have additional cost.
Raw v06-vm-cell-results.json.

### Columnar filter over 1M rows, two int16 columns

| Case | median filter+sum+count |
|---|---:|
| v0.5 unpack both + equivalent checked C++ int64 filter | 5.840230 ms |
| Vanta 0.6 direct packed filter | 0.333934 ms |
| C++ resident int64 filter | 0.251920 ms |
| C++ resident int16 filter | 0.132279 ms |

All cases selected 499909 rows, sum 8774467. Direct path ~17.5x faster
than unpacking every time and 73.8% lower peak RSS (5532 vs 21148 KiB)
in separate processes. No extra expanded payload vs 16,000,000 bytes of
int64 vectors. C++ resident arrays are faster on this host; their setup is
not included. VCL1 streamed frame+CRC 1.067991 ms vs flat copy+CRC
1.166430 ms; eliminates 4,000,044-byte contiguous staging buffer. CRCs
identical. Raw v06-columnar-results.txt.

### GZIP vs Zstandard, 4 MiB payloads each, level 3, eleven alternating trials

| Workload | codec | compress ms | decode ms | compressed bytes | peak RSS bytes |
|---|---|---:|---:|---:|---:|
| Repetitive synthetic events | gzip |15.336386|5.815885|303214|11149312|
| Repetitive synthetic events | zstd |5.826451|4.412583|194590|17145856|
| Random bytes | gzip |93.751326|2.212428|4195602|18591744|
| Random bytes | zstd |2.276874|1.100481|4194414|21008384|

Zstandard ~2.63x compression speed, ~1.32x decompression speed, 35.8% less
event wire storage; random ~41x compression speed, neither shrinks random
data. Compression throughput events 260.8 vs 686.5 MiB/s. Higher peak RSS
for Zstandard workspace despite smaller retained buffer. No universal codec
win; choose based on measured entropy, CPU, memory and latency.
Raw v06-codec-results.txt.

## Reproduction

```sh
# Core VVM: zlib development files. Full test suite additionally uses libzstd.
# Optional source provider: install project compression extra in your environment.
make test
python3 benchmarks/v06_execution.py --v05-root /path/to/extracted/vanta-v0.5
python3 benchmarks/v06_vm_cells.py --v05-root /path/to/extracted/vanta-v0.5
mkdir -p build
g++ -std=c++17 -O3 -DNDEBUG -march=native benchmarks/columnar.cpp -lz -o build/columnar
build/columnar
build/columnar packed
build/columnar materialized
g++ -std=c++17 -O3 -DNDEBUG -march=native benchmarks/fast_codec.cpp -lz -lzstd -o build/fast-codec
build/fast-codec
for kind in events random; do for codec in gzip zstd; do build/fast-codec "$codec" "$kind"; done; done
```

The complete source and native AOT code require a compatible C++17 compiler.
If libraries are in nonstandard locations, configure compiler include and
library paths (e.g. CPATH and LIBRARY_PATH). The source interpreter requires
Python >=3.11; optional zstandard>=0.24 for Zstd example. Linux verified;
macOS not verified. Rust compiler was unavailable; no Rust timings fabricated.
