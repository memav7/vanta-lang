# Security policy

Vanta 1.0.0-rc7 (the 1.0 Developer Preview) is a release candidate for bounded, trusted embedded compute; 1.0.0 GA is pending. Strict Linux subprocess isolation provides defense in depth, not certification (see docs/GA-ISOLATION.md). Trusted AST/AOT/embedding paths and the non-Linux resource-only fallback are not untrusted-workload sandboxes.

## Reporting vulnerabilities

If GitHub private vulnerability reporting is available, use the repository's
Security → Report a vulnerability feature. Otherwise open an issue requesting
a private reporting channel without posting vulnerability details, secrets,
customer data, exploit artifacts or private infrastructure information.

Include affected version, environment, minimal reproducible behavior, impact,
and suggested mitigation. Do not test against systems without permission.

## Supported deployment boundary

Use an explicitly pinned version and an isolated process/container with
filesystem/network restrictions and CPU, memory, PID, concurrency and
wall-time limits. Untrusted bytecode is supported only through
`vanta.isolation.run_isolated` with the strict policy on Linux; the C
embedding ABI and Python embedding run guest code inside the host process.
Embedding hosts should call Vanta on threads with at least 1 MiB of stack;
on smaller stacks deep programs fail with a runtime error rather than
crashing (see runtime/embed.h). Separate operator-controlled credentials and capabilities from guest
source. Treat untrusted bytecode, input and external dependency advisories as
untrusted; verify artifact provenance and signed advisory inputs independently.

See docs/GA-RELEASE-CHECKLIST.md for pending acceptance gates and
docs/SECURITY-REVIEW.md for the independent security review package.
