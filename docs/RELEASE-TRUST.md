# Offline release and advisory verification

Vanta separates a reviewed release's identity, package integrity and advisory
review from approval to deploy. A generated manifest is **unsigned** until a
maintainer signs it independently; no private signing key is shipped or created
by Vanta. The detached verifier requires the optional `cryptography` dependency.

## Source-release manifest

Create an archive from an explicitly approved immutable Git commit (not a
working tree). In a trusted checkout:

```sh
VERSION=1.0.0
COMMIT=$(git rev-parse "v$VERSION^{commit}")
git archive --format=zip --prefix=vanta/ --output=source.zip "$COMMIT"
python3 -m vanta.release manifest --archive source.zip --version "$VERSION" \
    --commit "$COMMIT" --output manifest.json
```

For a candidate, use its actual version, such as `1.0.0-rc6`, and approved
commit. Manifest generation checks the ZIP Git comment against the declared
commit but does **not** prove the comment is authentic. The release signer
must check the checkout and the required CI/security review evidence first.
Signing is performed outside this tool, using an independently controlled
Ed25519 key; for example, with an external key already provisioned on a trusted
signing system:

```sh
openssl pkeyutl -sign -rawin -inkey /secure/location/release-key.pem \
    -in manifest.json -out manifest.sig
```

Sign the **exact emitted JSON bytes**. The signature is 64 raw bytes, not hex
or base64. Distribute the archive, JSON and detached signature; distribute the
trusted public key via a separate authenticated channel (not a public key
inside the bundle supplied by an attacker).

Consumer verification:

```sh
python3 -m vanta.release verify --archive source.zip --manifest manifest.json \
    --signature manifest.sig --public-key /trusted/location/release-public.pem \
    --expected-version "$VERSION" --expected-commit "$COMMIT"
```

The consumer determines the expected version/commit from its own release
approval, not the unverified manifest. A mandatory expected version helps
reject older signed releases; specify expected commit too to pin one exact
release. The verifier authenticates the JSON, checks the SHA-256 and size of
the same immutable ZIP snapshot it inspects, checks all file hashes and lengths,
and verifies Git comment/manifest identity consistency. It rejects links,
special or privileged files, unsafe paths, duplicate names, case-insensitive
collisions and incompatible file/directory paths. Limits: 32 MiB archive,
128 MiB aggregate expanded size, 16 MiB/member, 4,096 entries. Only stored and
deflate ZIP compression are accepted. No extraction, build, installation, or
execution occurs. Keep the verified archive immutable and recheck the
hash before any later consumption. The verifier is not a sandbox or a proof
that code is benign; provenance, review, build reproducibility and installed
artifact verification are independent.

## Advisory feed authenticity and freshness

The `audit`, `patch`, and `stage-patch` commands accept the existing
`vanta-advisories-1` schema with exact affected Python package versions. For
production, use an independently trusted Ed25519 key and signed advisory
JSON. The opt-in `--max-advisory-age-days 7` freshness bound requires a signed
feed with a UTC RFC3339 seconds timestamp in `as_of` (for example,
`2026-12-24T00:00:00Z`). It rejects missing timestamps, future dates and dates
older than the bound relative to the trusted local clock. Unsigned test feeds
cannot be used with this bound. Allowed age is 1–30 days. Older signed feeds
remain accepted without a freshness policy for backward compatibility.

```sh
python3 -m vanta audit --sbom build/vanta.sbom.cdx.json \
    --advisories feed.json --signature feed.sig --public-key /trusted/feed.pub.pem \
    --max-advisory-age-days 7
python3 -m vanta stage-patch --sbom build/vanta.sbom.cdx.json \
    --advisories feed.json --signature feed.sig --public-key /trusted/feed.pub.pem \
    --max-advisory-age-days 7 --wheelhouse approved-wheels --output staging.json
```

Feed replay within the age window is still possible; maintain a monotonic
accepted-feed identity and version policy in the deployment system. The JSON
parser rejects duplicate object keys and non-finite numbers. The staging
command verifies a bounded snapshot of each approved wheel against the
authenticated digest before inspecting matching package name and version;
it does not extract wheels or change the active environment. Full dependency
resolution, vulnerability range evaluation, native/OS/container dependency
scans, reproducible artifact generation, testing and operator approval are
separate deployment steps. The source SBOM intentionally excludes its own
default filename, which avoids stale/self-referential hashes. It is not the
complete SBOM of an installed artifact.

Patch proposals and staging manifests do not modify or install packages.
The supported rollback pattern is to retain a separately signed, known-good
immutable artifact and promote it via an explicitly authorized rollout policy,
not to automatically downgrade a running service or override minimum-version
security policy. Vanta does not silently deploy updates or sign with a shipped
private key.
