# Supply chain: dependency lock, deployed inventory and rollback

This page covers three of the supply-chain items in GA-RELEASE-CHECKLIST.md.
How to verify a release manifest or advisory feed is in RELEASE-TRUST.md, and
how to tag a release is in GA-PROMOTION.md.

## 1. Locked dependencies

Vanta has **no required Python dependencies** (`dependencies = []` in
`pyproject.toml`). The native VM and embedding library link only the system
zlib and Zstandard (and OpenSSL for the TLS transport tests). Everything else
is an optional extra: `crypto`, `compression`, `inventory` and the database
drivers.

`ci/requirements.lock` pins every optional dependency CI installs, plus the
`setuptools` build backend, to an exact version with the SHA-256 hashes of
every published file. It is a universal lock: one file for Python 3.11 and
later on Linux and macOS, x86-64 and ARM. CI installs only from it:

```sh
python -m pip install --require-hashes -r ci/requirements.lock
python -m pip install --no-deps --no-build-isolation .
```

`--require-hashes` makes pip refuse any file whose hash isn't in the lock,
including transitive dependencies, and `--no-build-isolation` builds Vanta
with the locked `setuptools` instead of fetching the newest one.
`tests/test_supply.py` fails if an extra in `pyproject.toml` is missing from
the lock or an entry has no hash.

**To update the lock** (for example after a security advisory), regenerate it,
review the version changes in the diff, run the full CI and record the reason
in the release notes:

```sh
pip install uv
uv pip compile pyproject.toml ci/build-requirements.in \
  --extra crypto --extra compression --extra inventory --extra db-mongodb \
  --extra db-duckdb --extra db-postgres --extra db-mysql --extra db-redis \
  --universal --python-version 3.11 --generate-hashes --no-header \
  -o ci/requirements.lock
```

The lock governs CI and the release build. Applications that install Vanta
with extras resolve their own versions; they should keep their own lock.

## 2. Deployed inventory

The source SBOM (`sbom/vanta.sbom.cdx.json`) lists the hash of every file in
the source tree. It is **not** a complete inventory of a deployment. For each
deployment, record:

| What | Where it comes from |
|---|---|
| Vanta version and exact commit | The release tag; `BUILD-INFO.json` in a developer preview bundle (also records the compiler, platform and build time) |
| Every file shipped, with hashes | `SHA256SUMS` inside the bundle; the bundle's `.sha256` file and Sigstore signature (`.sigstore.json`) |
| Source provenance | The attested `vanta-source.zip`, its manifest and `SHA256SUMS` from the `attested-source` CI job |
| Python dependencies | `ci/requirements.lock` for Vanta's own build; the application's own lock for extras it installs |
| System libraries | The OS package versions of zlib, Zstandard and, if used, OpenSSL on the host. Bundles link them dynamically, so OS updates change them |
| Operator configuration | Isolation mode (`run_isolated` strict or not), resource limits, cgroup and namespace settings, database profiles and CA files. These are trusted inputs (SECURITY.md) |

Keep this record with each deployment, so that when an advisory arrives you
can tell which deployments it affects.

## 3. Rollback runbook

Use this when a published release turns out to have a security or
correctness problem.

1. **Assess.** Reproduce the problem, name the affected versions and decide
   the severity. For security issues, follow SECURITY.md and keep details
   private until a fix is out.
2. **Stop new adoption.** Edit the GitHub release: mark it as a pre-release
   and add a warning at the top of its notes naming the problem and the safe
   version. Do **not** delete the release or move or reuse its tag. Users and
   their locks refer to it, and its Sigstore attestations stay valid
   regardless, so deleting it hides history without revoking anything.
3. **Tell users how to roll back.** Point them to the previous good release.
   Its archive, checksums and signatures remain verifiable with
   `gh attestation verify FILE --repo memav7/vanta-lang` (see
   DEVELOPER-PREVIEW.md). Deployments roll back by reinstalling the previous
   bundle or tag. COMPATIBILITY.md pins the compiler and runtime as a pair,
   and an older runtime need not run newer compiler output, so roll back both
   and recompile bytecode that the bad release produced with the previous
   compiler; the previous VM rejects anything it doesn't support at load.
4. **Fix forward.** Release a patch version (for example 1.0.1) through the
   normal promotion steps in GA-PROMOTION.md, with a fully green CI run on the
   exact commit. A patch release never reuses a version number.
5. **Publish an advisory** for security issues: a GitHub security advisory
   naming affected and fixed versions, the impact and any workaround.
6. **Record it.** Add the incident, versions and fix to the release notes
   and, if it changes the deployment boundary, to SECURITY.md.

Sigstore build provenance cannot be revoked. It proves where a file came
from, not that the file is safe. Releases are withdrawn by the steps above,
not by removing their signatures.
