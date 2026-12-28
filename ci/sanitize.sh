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
"${CXX:-c++}" "${flags[@]}" runtime/test_register_vm.cpp runtime/verify.cpp runtime/execute.cpp -lz -lzstd -o runtime/build/sanitize/register
"${CXX:-c++}" "${flags[@]}" runtime/test_task_scope.cpp runtime/verify.cpp runtime/execute.cpp -lz -lzstd -o runtime/build/sanitize/task
"${CXX:-c++}" "${flags[@]}" runtime/test_mutation.cpp runtime/fuzz_execute.cpp runtime/verify.cpp runtime/execute.cpp -lz -lzstd -o runtime/build/sanitize/mutation
"${CXX:-c++}" "${flags[@]}" runtime/test_async_pool.cpp -o runtime/build/sanitize/async_pool
for test in verify execute memory simd packed register task async_pool; do
  UBSAN_OPTIONS=halt_on_error=1 runtime/build/sanitize/"$test"
done
UBSAN_OPTIONS=halt_on_error=1 runtime/build/sanitize/mutation tests/fuzz_corpus/* tests/fixtures/rc2/*.vbc
