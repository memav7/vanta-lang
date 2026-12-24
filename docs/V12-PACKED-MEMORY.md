# V1.2 checkpoint: bounded packed-integer encoding

The Python host API `PackedInts.from_values` now reuses its exclusively owned
signed-64-bit staging buffer when the selected wire width is eight bytes. For
narrower inputs, it releases that wider buffer before allocating the immutable
frame. CRC calculation reads a contiguous memory view and the frame is assembled
with one final copy, without first creating payload bytes.

The VPK1 wire format, adaptive signed widths, little-endian encoding, CRC,
integer-only contract, count and byte limits are unchanged. Input iterators
are still consumed once and bounded. The returned frame never borrows mutable
caller storage. A narrow non-replayable input still needs staging; this is not
an incremental network decoder, and it does not change the native C++ codecs.

## Measured on the development host

500,000 signed integers, Python 3.12.16 on Linux x86-64. Baseline:
`e324539e639f1c8a7f251b51684e357a460053da`. Both implementations were loaded
in the same process, warmed, compared in seeded alternating order over nine
timing samples, then measured separately with tracemalloc (one sample each).
Every result was checked against an independent struct/zlib wire oracle.

| Input | Baseline median | Optimized median | Speedup | Baseline peak | Optimized peak |
|---|---:|---:|---:|---:|---:|
| Wide iterator (8 bytes/item) | 219.69 ms | 163.35 ms | 1.34x | 11.64 MiB | 7.82 MiB |
| Narrow iterator (1 byte/item) | 243.30 ms | 144.77 ms | 1.68x | 4.98 MiB | 4.51 MiB |
| Prebuilt wide list | 56.65 ms | 62.69 ms | 0.90x | 7.63 MiB | 7.63 MiB |

The wide and narrow iterator traced peaks fell 32.8% and 9.6% respectively.
The wide-list measurement showed a roughly 10.7% slower median with virtually
unchanged peak allocation; it is not evidence of a list speedup. The shared
development host exhibited substantial timing variance, so repeat in a
dedicated runner before enforcing a threshold. Peak allocation is measured
using Python tracemalloc, not process RSS, and excludes pre-created input and
oracle data. Native allocations may not be represented. These results are not
native interpreter/AOT, C++, Java or Rust comparisons.

## Reproduce and validate

```bash
python3 -m unittest discover -s tests -p test_v12_packed_memory.py -v
python3 -m unittest discover -s tests -p test_data.py -v
python3 benchmarks/v12_packed_memory.py --count 500000 --rounds 9
```

Supply `--baseline-source PATH` in a source archive without Git history,
using only a trusted copy of the baseline Python module. The checked-in
`benchmarks/v12-packed-memory-results.json` contains all measured samples,
wire hashes, environment information and the exact baseline/candidate source
hashes. Do not treat machine-specific timing values as a universal guarantee.

All three dedicated test groups and all ten existing data test groups
(including native signed-width roundtrips, wire interoperability and gzip)
passed on the development host.
