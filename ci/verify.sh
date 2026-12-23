#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ "$(uname -s)" == Darwin ]] && command -v brew >/dev/null; then
  zstd="$(brew --prefix zstd)"
  openssl="$(brew --prefix openssl@3)"
  export CPPFLAGS="${CPPFLAGS:-} -I$zstd/include -I$openssl/include"
  export LDFLAGS="${LDFLAGS:-} -L$zstd/lib -L$openssl/lib"
fi
make test portability-regression
python3 -m vanta run examples/v08_structured.vanta --engine vm
python3 -m vanta aot examples/v08_structured.vanta -o build/ci-structured
build/ci-structured
