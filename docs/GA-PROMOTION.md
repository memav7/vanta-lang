# 1.0 GA release promotion

Do not create or move `v1.0.0` until mandatory evidence in `GA-RELEASE-CHECKLIST.md` is satisfactory for the exact release commit.

1. Push the candidate commit and tag without rewriting public history. Inspect all four platform jobs, both sanitizer compiler jobs and verifier fuzzing. Resolve failures; do not waive them silently.
2. Review syscall denial tests, compatibility fixtures, external-driver integration results, artifact inventory and advisory freshness. Obtain independent security review and sign off on the supported deployment boundary.
3. When evidence is adequate, update version strings in `pyproject.toml`, `vanta/__init__.py`, `runtime/main.cpp`, README and release notes to 1.0.0. Regenerate the source SBOM. Commit and push the promotion, and run required checks again on that exact commit.
4. Inspect the archive from `attested-source`. Verify provenance via `gh attestation verify vanta-source.zip --repo memav7/vanta-lang`, and verify the checksum and exact commit ID. Use the separately trusted detached manifest verification for distributions requiring an operator signing root.
5. Only then annotate `v1.0.0` on the tested commit and push the tag normally. The tag push reruns every gate on that commit, signs the four platform bundles and the source archive with Sigstore build provenance, and the `release-draft` job then checks the tag matches the code version, verifies every signature (exact commit, `verify.yml` signer) and checksum, and creates a **draft** GitHub release with the files, their `.sigstore.json` signatures and a combined `SHA256SUMS`. A tag containing `-rc` is drafted as a pre-release.
6. Review the draft, replace its notes with the release notes, scope and limitations, and publish it. Never overwrite a released GA tag; use patch releases instead.

Private trust roots, signing keys and production credentials must remain outside the repository. Source SBOM is not complete deployed inventory. Publication is not independent sandbox certification.
