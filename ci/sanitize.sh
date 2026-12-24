#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p runtime/build/sanitize
flags=(-std=c++17 -O1 -g -pthread -D_FORTIFY_SOURCE=2 -fsanitize=address,undefined -fno-omit-frame-pointer)
"${CXX:-c++}" "${flags[@]}" runtime/test_verify.cpp runtime/verify.cpp -o runtime/build/sanitize/verify
"${CXX:-c++}" "${flags[@]}" runtime/test_execute.cpp runtime/verify.cpp runtime/execute.cpp -lz -lzstd -o runtime/build/sanitize/execute
"${CXX:-c++}" "${flags[@]}" runtime/test_memory.cpp -o runtime/build/sanitize/memory
"${CXX:-c++}" "${flags[@]}" runtime/test_simd.cpp -lz -o runtime/build/sanitize/simd
"${CXX:-c++}" "${flags[@]}" runtime/test_packed_kernels.cpp -lz -o runtime/build/sanitize/packed
for test in verify execute memory simd packed; do
  UBSAN_OPTIONS=halt_on_error=1 runtime/build/sanitize/"$test"
done
