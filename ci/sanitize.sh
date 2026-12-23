#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p runtime/build/sanitize
flags=(-std=c++17 -O1 -g -pthread -fsanitize=address,undefined -fno-omit-frame-pointer)
"${CXX:-c++}" "${flags[@]}" runtime/test_verify.cpp runtime/verify.cpp -o runtime/build/sanitize/verify
"${CXX:-c++}" "${flags[@]}" runtime/test_execute.cpp runtime/verify.cpp runtime/execute.cpp -lz -lzstd -o runtime/build/sanitize/execute
"${CXX:-c++}" "${flags[@]}" runtime/test_memory.cpp -o runtime/build/sanitize/memory
for test in verify execute memory; do
  UBSAN_OPTIONS=halt_on_error=1 runtime/build/sanitize/"$test"
done
