#!/usr/bin/env sh
# Checks this developer preview on the current machine: every tour example on
# the interpreter, the native VM and the AOT backend, the test runner and the
# Python embedding example. Exit status is non-zero on any mismatch.
set -u
here=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
vanta="$here/bin/vanta"
work=$(mktemp -d "${TMPDIR:-/tmp}/vanta-selftest.XXXXXX")
trap 'rm -rf "$work"' EXIT
pass=0; fail=0
check() { # name expected-file command...
    name=$1; want=$2; shift 2
    if "$@" >"$work/out" 2>"$work/err" && cmp -s "$work/out" "$want"; then
        pass=$((pass+1)); echo "PASS $name"
    else
        fail=$((fail+1)); echo "FAIL $name"; sed 's/^/    /' "$work/err" | head -5
    fi
}
"$vanta" --version
for src in "$here"/examples/tour/*.vanta; do
    base=$(basename "$src" .vanta); want="$here/examples/tour/$base.expected"
    check "$base interpreter" "$want" "$vanta" run "$src"
    check "$base vm" "$want" "$vanta" run "$src" --engine vm
    if [ "${VANTA_SELFTEST_SKIP_AOT:-0}" != 1 ]; then
        check "$base aot" "$want" sh -c '"$1" aot "$2" -o "$3" >/dev/null && "$3"' _ "$vanta" "$src" "$work/$base"
    fi
done
printf 'PASS test_leap_2000\nPASS test_leap_2024\nPASS test_not_leap_1900\n3/3 passed\n' >"$work/tests.expected"
check "vanta test" "$work/tests.expected" "$vanta" test "$here/examples/tour/08_tests.vanta"
check "python embedding" "$here/examples/tour/09_embed_policy.expected" \
    env PYTHONPATH="$here" "${PYTHON:-python3}" "$here/examples/tour/09_embed_policy.py"
echo "$pass passed, $fail failed"
[ "$fail" -eq 0 ]
