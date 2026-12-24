# Security policy

Vanta 1.0.0 is a stable-version promotion build for bounded, trusted embedded compute; final public GA promotion is pending. Strict Linux subprocess isolation provides defense in depth, not certification (see docs/GA-ISOLATION.md). Trusted AST/AOT/embedding paths and the non-Linux resource-only fallback are not untrusted-workload sandboxes.

## Reporting vulnerabilities

If GitHub private vulnerability reporting is available, use the repository's
Security → Report a vulnerability feature. Otherwise open an issue requesting
a private reporting channel without posting vulnerability details, secrets,
customer data, exploit artifacts or private infrastructure information.

Include affected version, environment, minimal reproducible behavior, impact,
and suggested mitigation. Do not test against systems without permission.

## Supported deployment boundary

Use an explicitly pinned version and an isolated process/container with
filesystem/network restrictions and CPU, memory, concurrency and wall-time
limits. Separate operator-controlled credentials and capabilities from guest
source. Treat untrusted bytecode, input and external dependency advisories as
untrusted; verify artifact provenance and signed advisory inputs independently.

See docs/GA-RELEASE-CHECKLIST.md for pending acceptance gates.
