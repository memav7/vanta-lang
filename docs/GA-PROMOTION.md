# 1.0 GA release promotion

Do not create or move `v1.0.0` until mandatory evidence in `GA-RELEASE-CHECKLIST.md` is satisfactory for the exact release commit.

1. Push the candidate commit and tag without rewriting public history. Inspect the three platform jobs in CI (Linux x86-64, Linux ARM64, macOS x86-64), both sanitizer compiler jobs and verifier fuzzing. macOS arm64 is not in CI: run `ci/verify.sh`, `ci/devpreview.sh` and `ci/aot-werror.sh` on Apple Silicon on the exact commit and record the result in GA-RELEASE-CHECKLIST.md, unless public CI for it has been restored. Resolve failures; do not waive them silently.
2. Review syscall denial tests, compatibility fixtures, external-driver integration results, artifact inventory and advisory freshness. Obtain independent security review and sign off on the supported deployment boundary. Record the scope, reserved name and limitation decisions in `GA-SIGNOFF.md`.
3. When evidence is adequate, update version strings in `pyproject.toml`, `vanta/__init__.py`, `runtime/main.cpp`, README and release notes to 1.0.0. Regenerate the source SBOM. Commit and push the promotion, and run required checks again on that exact commit.
4. Inspect the archive from `attested-source`. Verify provenance via `gh attestation verify vanta-source.zip --repo memav7/vanta-lang`, and verify the checksum and exact commit ID. Use the separately trusted detached manifest verification for distributions requiring an operator signing root.
5. Only then annotate `v1.0.0` on the tested commit, push the tag normally, and publish the verified archive, checksum, provenance, scope and limitations. Never overwrite a released GA tag; use patch releases instead.

Private trust roots, signing keys and production credentials must remain outside the repository. Source SBOM is not complete deployed inventory. Publication is not independent sandbox certification.
