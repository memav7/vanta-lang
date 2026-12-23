# Security policy

Vanta is currently a release candidate. It is not certified to run potentially
hostile workloads in a shared process without independent isolation.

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
