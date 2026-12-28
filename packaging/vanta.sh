#!/usr/bin/env sh
# Vanta developer preview launcher: runs the bundled toolchain with the
# bundled native VVM, embedding library and AOT headers.
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
PYTHONPATH="$here${PYTHONPATH:+:$PYTHONPATH}" exec "${PYTHON:-python3}" -m vanta "$@"
