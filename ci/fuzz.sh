#!/usr/bin/env bash
# libFuzzer with ASan and UBSan on three targets:
#   verifier  - load and verify bytecode (fuzz_verify.cpp)
#   execute   - load, verify and run bytecode under tight limits (fuzz_execute.cpp)
#   decoders  - native decoders reachable from guest Bytes (fuzz_decoders.cpp)
# VANTA_FUZZ_RUNS sets the run count per target; VANTA_FUZZ_SECONDS caps each
# target's wall time (default 300) so CI stays bounded.
set -euo pipefail
cd "$(dirname "$0")/.."
build=runtime/build/fuzz
runs="${VANTA_FUZZ_RUNS:-20000}"
seconds="${VANTA_FUZZ_SECONDS:-300}"
cxx="${CXX:-clang++}"
flags=(-std=c++17 -O1 -g -fsanitize=fuzzer,address,undefined -fno-sanitize-recover=undefined -fno-omit-frame-pointer -Iruntime)
mkdir -p "$build/corpus" "$build/exec-corpus" "$build/decoder-corpus"

# Bytecode seeds: the hand-made corpus, the RC2 golden files and every example
# compiled to current bytecode, so execution starts from verified programs.
cp tests/fuzz_corpus/* tests/fixtures/rc2/*.vbc "$build/corpus/"
cp "$build/corpus/"* "$build/exec-corpus/"
for src in examples/*.vanta examples/tour/*.vanta; do
  case "$src" in examples/rejected-*) continue;; esac
  # Examples that need host-supplied natives (such as argInts) don't compile alone.
  python3 -m vanta compile "$src" -o "$build/exec-corpus/$(basename "$src" .vanta).vbc" >/dev/null 2>&1 || true
done

# Decoder seeds: first byte selects the decoder, next two set the output cap.
python3 - "$build/decoder-corpus" <<'PY'
import gzip, pathlib, sys
from vanta.data import PackedInts
out = pathlib.Path(sys.argv[1])
cap = b"\x40\x00"  # 0x4000 * 16 = 256 KiB
packed = [PackedInts.from_values(v).to_wire() for v in ([], [1, 2, 3], [-5, 70000, 2**40], list(range(300)))]
seeds = {f"packed{i}": b"\x00" + cap + p for i, p in enumerate(packed)}
seeds["gzip"] = b"\x01" + cap + gzip.compress(b"vanta " * 200)
try:
    import zstandard
    seeds["zstd"] = b"\x02" + cap + zstandard.ZstdCompressor().compress(b"vanta " * 200)
except ImportError:
    pass
seeds["utf8"] = b"\x03" + cap + "héllo, 世界".encode()
seeds["ascii"] = b"\x04" + cap + b"hello"
seeds["latin1"] = b"\x05" + cap + bytes(range(256))
seeds["hex"] = b"\x06" + cap + b"00ff10ab"
k, v = packed[2], packed[1]
seeds["vcl1"] = b"\x07" + cap + b"VCL1" + len(k).to_bytes(4, "little") + len(v).to_bytes(4, "little") + k + v
for name, data in seeds.items():
    (out / name).write_bytes(data)
PY

"$cxx" "${flags[@]}" runtime/fuzz_verify.cpp runtime/verify.cpp -o "$build/verifier"
"$cxx" "${flags[@]}" runtime/fuzz_execute.cpp runtime/verify.cpp runtime/execute.cpp -lz -lzstd -o "$build/execute"
"$cxx" "${flags[@]}" runtime/fuzz_decoders.cpp -lz -lzstd -o "$build/decoders"

common=(-runs="$runs" -max_total_time="$seconds" -max_len=65536 -timeout=10 -rss_limit_mb=2048)
"$build/verifier" "${common[@]}" "$build/corpus"
"$build/execute" "${common[@]}" "$build/exec-corpus"
"$build/decoders" "${common[@]}" "$build/decoder-corpus"
