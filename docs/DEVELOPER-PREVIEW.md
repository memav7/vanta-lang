# Vanta 1.0 Developer Preview (1.0.0-rc7)

The developer preview is a prebuilt, self-contained Vanta toolchain for one
platform. You can try the language, the native VM, the AOT compiler and the
embedding SDK without cloning the repository or running `make`.

It is a **preview, not the GA release**: release candidate 1.0.0-rc7.
`vanta --version` reports `Vanta 1.0.0rc7` and the VM reports
`VVM 1.0.0-rc7`. `BUILD-INFO.json` in the bundle records the exact commit
and build time. GA still needs the evidence listed in
[GA-RELEASE-CHECKLIST.md](GA-RELEASE-CHECKLIST.md). Most importantly, it needs
an independent security review. Do not use the preview as a security boundary
for untrusted code in production.

## Get a bundle

Every CI run triggered by a push (not by a pull request) builds, self-tests
and uploads one bundle per platform as a workflow artifact named
`vanta-1.0.0-rc7-<os>-<arch>`. The platforms are Linux x86-64, Linux
ARM64, macOS ARM64 and macOS x86-64. Download one from the run's Summary page
or with `gh run download <run-id>`. To build one locally from a checkout:

```sh
bash ci/devpreview.sh        # or: make dev-preview
```

This writes `dist/vanta-1.0.0-rc7-<os>-<arch>.tar.gz` and a `.sha256`
file. It then extracts the archive to a scratch directory and runs the
self-test against the extracted copy.

The same code, labelled `1.0.0-devpreview` before the rc7 rename, built and
self-tested on all four platforms in commit `52b1dde`
([run 52331129718](https://github.com/memav7/vanta-lang/actions/runs/52331129718)).
The rc7 bundles come from the CI run on the rc7 commit. From `391f2ca` onwards
CI builds the Linux and macOS x86-64 bundles; the macOS arm64 bundle is built
locally with `make dev-preview`.

## Requirements

| Needed for | Linux (Debian/Ubuntu) | macOS (Homebrew) |
|---|---|---|
| Everything | Python 3.11+ | Python 3.11+ |
| Native VM and embedding | `zlib1g`, `libzstd1` (usually preinstalled) | `brew install zstd` |
| AOT compilation | `g++` or `clang++` (C++17), `zlib1g-dev`, `libzstd-dev` | Xcode command-line tools, `brew install zstd` |

The preview has no Python package dependencies. Optional extras such as
`cryptography` and `zstandard` are only needed for the host security and
streaming APIs and for Zstd on the source interpreter.

## Install and verify

Bundles built by CI are signed with Sigstore build provenance: each
`.tar.gz` comes with a `.tar.gz.sigstore.json` signature bundle that ties it
to the exact commit and to this repository's `verify.yml` workflow. Verify the
signature first (needs the [GitHub CLI](https://cli.github.com/)), then the
checksum:

```sh
gh attestation verify vanta-1.0.0-rc7-linux-x86_64.tar.gz --repo memav7/vanta-lang \
    --bundle vanta-1.0.0-rc7-linux-x86_64.tar.gz.sigstore.json \
    --signer-workflow memav7/vanta-lang/.github/workflows/verify.yml
shasum -a 256 -c vanta-1.0.0-rc7-linux-x86_64.tar.gz.sha256
tar -xzf vanta-1.0.0-rc7-linux-x86_64.tar.gz
cd vanta-1.0.0-rc7-linux-x86_64
./bin/vanta-selftest                 # 26 checks; VANTA_SELFTEST_SKIP_AOT=1 skips AOT
export PATH="$PWD/bin:$PATH"
```

`SHA256SUMS` inside the bundle lists every file it contains. Without the
`--bundle` flag, `gh attestation verify` fetches the signature from GitHub
instead. A bundle you build locally with `ci/devpreview.sh` is not signed.

## Five-minute tour

```sh
vanta run examples/tour/01_basics.vanta               # source interpreter
vanta run examples/tour/06_policy.vanta --engine vm   # verified bytecode on the native VVM
vanta aot examples/tour/03_records_enums.vanta -o shapes && ./shapes
vanta test examples/tour/08_tests.vanta
python3 examples/tour/09_embed_policy.py              # embed a policy in Python
```

| Example | Shows |
|---|---|
| `01_basics` | Types, `let`/`var`, operators, conversions, `if`/`while`/`for` |
| `02_functions` | Typed functions, recursion, generic specialization |
| `03_records_enums` | Records, enums with payloads, exhaustive `match` |
| `04_errors` | `Result`, `Option`, `?` propagation, fatal faults |
| `05_collections` | Lists, sorting/search, `SortedMap`, `SortedSet` |
| `06_policy` | A realistic access-control policy with typed decisions |
| `07_data` | Bytes, packed integer vectors, bounded compression |
| `08_tests` | Unit tests with `vanta test` |
| `09_embed_policy.py` | Python host: compile once, invoke many times, enforce budgets |

Each example has a `.expected` file with its exact output on every engine.
The language itself is described in [LANGUAGE.md](LANGUAGE.md). Embedding
from C and C++ is covered in [EMBEDDING.md](EMBEDDING.md), `runtime/embed.h`
and `examples/embed_cpp.cpp`. Longer task-oriented recipes are in
[USAGE.md](USAGE.md).

## Your own program

```sh
cat > hello.vanta <<'EOF'
fn greet(name: String) -> String { return "Hello, " + name; }
fn main() { print(greet("developer")); }
EOF
vanta check hello.vanta
vanta run hello.vanta --engine vm
vanta compile hello.vanta -o hello.vbc && runtime/build/vvm verify hello.vbc
```

## Bundle layout

```
bin/vanta, bin/vanta-selftest     launcher and self-test
vanta/                            Python toolchain (CLI, compiler, SDK, host APIs)
runtime/build/vvm                 native verifier and VM
runtime/build/libvanta_embed.*    C embedding library (ABI v1); header: runtime/embed.h
runtime/*.hpp, *.cpp, Makefile    AOT headers and full native sources
examples/, docs/                  examples with golden outputs and documentation
BUILD-INFO.json, SHA256SUMS       build provenance and file checksums
```

## Known limitations of the preview

- Bundle signatures prove which commit and CI workflow built a bundle on
  GitHub-hosted runners. They are not code signing for macOS Gatekeeper
  (no Apple notarization) and not an independent security review.
- Binaries link the system zlib and Zstandard dynamically and target the CI
  runner OS versions (Ubuntu 24.04, macOS 15). Windows is not supported.
- See the language limitations in [LANGUAGE.md](LANGUAGE.md#known-limitations-in-10),
  for example no string formatting and no list append.

## Feedback

Report bugs and usability problems as GitHub issues. Include `BUILD-INFO.json`
and the output of `bin/vanta-selftest`. Report vulnerabilities privately as
described in [SECURITY.md](../SECURITY.md), not in a public issue.
