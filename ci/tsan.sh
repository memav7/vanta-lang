#!/usr/bin/env bash
# Independent race-detection build, not combined with ASan/UBSan.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p runtime/build/tsan
flags=(-std=c++17 -O1 -g -pthread -fsanitize=thread -fno-omit-frame-pointer)
"${CXX:-g++}" "${flags[@]}" runtime/test_work_pool.cpp -o runtime/build/tsan/work_pool
"${CXX:-g++}" "${flags[@]}" runtime/test_task_scope.cpp runtime/verify.cpp runtime/execute.cpp -lz -lzstd -o runtime/build/tsan/task_scope
"${CXX:-g++}" "${flags[@]}" runtime/test_async_pool.cpp -o runtime/build/tsan/async_pool
for test in work_pool task_scope async_pool; do
  TSAN_OPTIONS=halt_on_error=1 runtime/build/tsan/"$test"
done
