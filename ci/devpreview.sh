#!/usr/bin/env bash
# Build a self-contained Vanta developer preview bundle for this platform:
#   dist/vanta-<version>-devpreview-<os>-<arch>.tar.gz (+ .sha256)
# The bundle holds the Python toolchain, the native VVM, the C embedding
# library and header, AOT runtime headers, examples, docs and a self-test.
# It is then extracted to a scratch directory and self-tested from there.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ "$(uname -s)" == Darwin ]] && command -v brew >/dev/null; then
  zstd="$(brew --prefix zstd)"; openssl="$(brew --prefix openssl@3)"
  export CPPFLAGS="${CPPFLAGS:-} -I$zstd/include -I$openssl/include"
  export LDFLAGS="${LDFLAGS:-} -L$zstd/lib -L$openssl/lib"
fi
make runtime embed

version=$(python3 -c 'from vanta import __version__; print(__version__)')
os=$(uname -s | tr '[:upper:]' '[:lower:]'); arch=$(uname -m)
case "$arch" in aarch64) arch=arm64;; amd64) arch=x86_64;; esac
name="vanta-$version-devpreview-$os-$arch"
commit=$(git rev-parse HEAD 2>/dev/null || echo unknown)
dirty=$(git status --porcelain 2>/dev/null | grep -q . && echo true || echo false)
out=dist/$name
rm -rf "$out" "dist/$name.tar.gz" "dist/$name.tar.gz.sha256"
mkdir -p "$out/bin" "$out/runtime/build"

# Source files: tracked plus not-yet-committed, never ignored build output.
git ls-files --cached --others --exclude-standard -- \
    vanta examples docs runtime README.md LICENSE SECURITY.md CONTRIBUTING.md Makefile pyproject.toml \
  | while read -r f; do [[ -f "$f" ]] && mkdir -p "$out/$(dirname "$f")" && cp -p "$f" "$out/$f"; done
cp -p runtime/build/vvm "$out/runtime/build/"
cp -p runtime/build/libvanta_embed.* "$out/runtime/build/"
install -m 0755 packaging/vanta.sh "$out/bin/vanta"
install -m 0755 packaging/selftest.sh "$out/bin/vanta-selftest"
cp -p docs/DEVELOPER-PREVIEW.md "$out/PREVIEW.md"
cat > "$out/BUILD-INFO.json" <<JSON
{"name": "$name", "version": "$version", "channel": "developer-preview",
 "commit": "$commit", "uncommitted_changes": $dirty,
 "platform": "$os-$arch", "built_utc": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
 "cxx": "$(${CXX:-c++} --version | head -1)", "python_min": "3.11"}
JSON
sha() { if command -v sha256sum >/dev/null; then sha256sum "$@"; else shasum -a 256 "$@"; fi; }
(cd "$out" && find . -type f ! -name SHA256SUMS | LC_ALL=C sort | while read -r f; do sha "$f"; done > SHA256SUMS)
tar -C dist -czf "dist/$name.tar.gz" "$name"
(cd dist && sha "$name.tar.gz" > "$name.tar.gz.sha256")

# Smoke-test the archive as a user would: extracted elsewhere, no checkout.
check=$(mktemp -d); trap 'rm -rf "$check"' EXIT
tar -C "$check" -xzf "dist/$name.tar.gz"
(cd "$check" && "$check/$name/bin/vanta-selftest")
echo "built dist/$name.tar.gz"
cat "dist/$name.tar.gz.sha256"
