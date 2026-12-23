# Vanta 1.0.0-rc2 — v0.8 patch integration

The supplied vanta-fixes.patch applied cleanly (Claude's v0.8 fixes). The changes are integrated into 1.0 RC1 without replacing the RC1 runtime/type-system work. RC2 is a new source archive; RC1 remains available unchanged.

| Area | Change |
|---|---|
| Supply chain | Index all exact affected versions in the supplied advisory feed; a fixed candidate affected by any other advisory for the same normalized package is withheld from the patch plan. Manual investigation is required. |
| HTTP | HEAD representation Content-Length may exceed the response byte limit; duplicate lengths, ambiguous Transfer-Encoding framing, malformed lengths, and oversized received bodies remain rejected. GET retains its length and body limits. |
| Upload | Non-ASCII attestation is rejected as SecurityError rather than leaking an unexpected TypeError from hmac.compare_digest. |
| MongoDB | BSON Int64 is converted to ordinary int before strict scalar schema and signed 64-bit payload validation. Integration additionally verifies the actual optional BSON class, not a spoofable module-name match. |
| Module loader | Import statements accept a trailing hash comment, consistent with source tokenization. |
| Formatter | Multiple consecutive closing braces on a line are accounted for in indentation. |

Additional hardening: HTTP length must consist of ASCII digits, including for HEAD. Regression tests cover duplicate length, conflicting transfer-encoding, excessive GET header and HEAD body, malformed HEAD header and spoofed BSON type rejection.

## Before/after checks
The six tests provided in the patch found 2 failures and 3 errors on RC1, with the PyMongo test skipped due to a missing optional dependency. After the patch and two extra tests, seven tests passed and the same dependency-specific test skipped. Real PyMongo/BSON behavior remains to be exercised where PyMongo is installed. No live vendor database was used.

The advisory protection only considers exact versions present in the explicitly supplied feed, not all possible vulnerabilities. It neither installs nor deploys patches. Native macOS and independent security review remain required for a stable GA release.

Supplied patch SHA-256: `de2b23aae7657d2af207a3ec8eed29348ad0a889b9331687af5efc9ff827e021`.

## Complete verification
On Linux, `make -j2 test portability-regression` completed successfully. 159 Python/cross-engine tests ran: 158 passed and one (real BSON Int64) skipped for unavailable PyMongo. All 15 native test suites plus C11 embedding ABI and portable float/verifier build checks passed. See V10-RC2-VERIFICATION.txt.
