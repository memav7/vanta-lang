#!/usr/bin/env bash
# Compile the AOT C++ generated for every example with warnings as errors.
# Catches warnings in runtime/aot.hpp and in generated code that would break
# downstream builds using -Werror. Set CXX to choose the compiler.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ "$(uname -s)" == Darwin ]] && command -v brew >/dev/null; then
  export CPPFLAGS="${CPPFLAGS:-} -I$(brew --prefix zstd)/include"
fi
out=runtime/build/aot-werror
mkdir -p "$out"
cxx="${CXX:-c++}"
flags=(-std=c++17 -O3 -DNDEBUG -pthread -Wall -Wextra -Wpedantic -Werror -Iruntime)
checked=0
for src in examples/*.vanta examples/tour/*.vanta; do
  case "$src" in examples/rejected-*) continue;; esac
  name="$(basename "$src" .vanta)"
  python3 -m vanta aot "$src" --emit-cpp -o "$out/$name.cpp" >/dev/null
  # shellcheck disable=SC2086  # CPPFLAGS is a space-separated flag list
  "$cxx" "${flags[@]}" ${CPPFLAGS:-} -c "$out/$name.cpp" -o "$out/$name.o"
  checked=$((checked + 1))
done
echo "aot -Werror: $checked generated programs compiled cleanly with $cxx"
