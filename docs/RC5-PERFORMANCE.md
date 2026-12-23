# RC5 performance and validation

RC5 improves the native VPK1 integer frame serializer. The packed frame is sized
once and encoding dispatches once per width (1, 2, 4 or 8 bytes). Each value
then writes its little-endian fixed-width representation without repeated
vector push operations. The immutable payload and serialized frame continue
to share one byte buffer. Frame layout, bounds checks, signed extrema and
CRC32 are unchanged. This is not a change to the VPK1 wire format.

## Measured on one Linux host

AMD EPYC 9V74; GCC 14.2.0; Python 3.12.16. Both native executables used the
same C++17, -O3, -DNDEBUG and -march=native flags; the baseline header comes
directly from tag `v1.0.0-rc2`. A deterministic million-value workload at
each width was checked on every iteration via exact native round-trip
equality, shared owner identity, and independent Python wire length/CRC32.
The dedicated unit test compares the *complete* wire bytes from C++ and
Python on empty, signed-extrema and mixed-sign fixtures.

93 in-process samples per width and engine (3 shuffled paired batches of
31 measurements; warm-up excluded). Median times, milliseconds:

| bytes / integer | RC2 pack | RC5 candidate pack | Median speedup | RC2 p99 | RC5 p99 | Child peak RSS median (both, MiB) |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 1.642 | 0.855 | 1.92x | 2.359 | 3.808 | 17.88 |
| 2 | 2.301 | 1.387 | 1.66x | 7.836 | 7.177 | 18.88 |
| 4 | 3.767 | 2.545 | 1.48x | 26.232 | 4.949 | 20.75 |
| 8 | 9.966 | 7.194 | 1.39x | 18.113 | 49.028 | 24.59 / 24.60 |

Full samples, medians, p95 and p99 (encode and validated decode), frame
sizes, oracle hashes and compiler metadata:
[`benchmarks/rc5-pack-results.json`](../benchmarks/rc5-pack-results.json).
The 1- and 8-byte tails regressed in this run; shared-host timing, allocator
effects and background activity are uncontrolled. No RSS reduction was
observed. No language-wide claim of being faster than C++ or Rust follows
from this codec comparison. The native optimization uses C++ itself.

## Reproduce

Linux or macOS, C++17 compiler, zlib development headers, Python 3.12+
and a git checkout containing the RC2 tag:

```sh
python3 benchmarks/rc5_run.py --pack-only --rounds 31 --batches 3 \
  --native-cpu --output benchmarks/rc5-pack-results.json
make runtime
python3 benchmarks/rc5_run.py --rounds 31 --batches 3 \
  --output benchmarks/rc5-results.json
python3 -m unittest discover -s tests -p test_rc5_benchmark.py -v
```

For a source archive without the Git tag, pass
`--baseline-root /path/to/rc2/source`. Use `--require-rust` for a full
comparison that fails explicitly if a real Rust compiler is missing.
The runner checks every engine's stdout against an independent reference
and records SHA-256 of the expected output. Compilation is excluded from
cold-process execution measurements; cold wall-clock latency includes
startup and I/O and is not an in-process throughput benchmark. Native
references generate their input, whereas the Vanta source embeds the
identical generated input; their algorithms and compilation flags are
not necessarily identical. Rust is never simulated if unavailable.

The percentile method is nearest rank. For 93 samples, p99 is the maximum,
not a stable long-run SLO estimate. Peak RSS comes from per-child
`wait4` usage (Linux KiB normalized to bytes, macOS bytes) in a small native
launcher, avoiding the Python benchmark parent’s pre-exec memory high-water mark.
It includes round-trip live input, output and executable/runtime, and cannot
isolate retained packed memory or request memory.
The raw 3 RSS observations per engine/width are too few for meaningful
tail-RSS inference. Codec optimization is not proof of production memory
requirements; repeat with a controlled host, ISA and allocator before
making deployment or latency guarantees.

## Cold process comparison

A separate 31-sample run used the final VVM `1.0.0-rc5` build (VBC 3)
on the same host, with fresh native launcher measurement. All observed
stdout matched the oracle; compile time was excluded. Results in
[`benchmarks/rc5-results.json`](../benchmarks/rc5-results.json).

Median elapsed time (ms) and peak RSS (MiB):

| Workload | AST ms / MiB | VVM ms / MiB | AOT ms / MiB | C++ ms / MiB |
|---|---:|---:|---:|---:|
| 20k integer LCG | 327.693 / 21.24 | 13.853 / 2.00 | 2.155 / 1.50 | 2.068 / 1.50 |
| 2,048 integer sort/search | 171.317 / 23.00 | 4.111 / 2.38 | 2.256 / 1.62 | 2.145 / 1.50 |
| 2,048 square reduction | 157.990 / 23.00 | 4.893 / 2.38 | 1.850 / 1.62 | 2.365 / 1.50 |

AOT is near native C++ process latency on these workloads; two were
slightly slower and the square reduction faster in this observed run.
The last comparison includes algorithm/thread-overhead differences.
The median differences are not evidence of a statistically significant
advantage. Rust is unavailable on the test host (`rustc` not found),
so no Rust result is quoted. Repeat on controlled Linux and macOS
hardware with real Rust installed and more samples before publishing
a general cross-language performance claim.
