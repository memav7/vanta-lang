#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p runtime/build/fuzz/corpus
cp tests/fuzz_corpus/* runtime/build/fuzz/corpus/
cp tests/fixtures/rc2/*.vbc runtime/build/fuzz/corpus/
"${CXX:-clang++}" -std=c++17 -O1 -g -fsanitize=fuzzer,address,undefined -fno-omit-frame-pointer runtime/fuzz_verify.cpp runtime/verify.cpp -o runtime/build/fuzz/verifier
runtime/build/fuzz/verifier -runs="${VANTA_FUZZ_RUNS:-20000}" -max_len=65536 runtime/build/fuzz/corpus
