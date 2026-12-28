# Project skills

These 15 skills were copied from [ECC](https://github.com/affaan-m/ECC)
(commit `6acabc299e46ac0a3df496d80a99e1463bda78df`, v2.2.3) under the MIT License; see
[LICENSE-ECC](LICENSE-ECC). They were chosen for vanta-lang's Python and C++17
code, security focus, and benchmarks. The rest of ECC (other skills, agents,
commands, hooks) was deliberately not installed.

Local changes:
- `security-review` was renamed to `ecc-security-review` so it does not
  clash with Claude Code's built-in `/security-review`.

Notes:
- `security-scan` runs the third-party npm package `ecc-agentshield` via
  `npx`. Review that package before letting it run, especially with `--fix`.
- `tdd-workflow` Step 0 looks for an ECC helper script that is not vendored
  here; it stops when the script is missing, and Claude should fall back to
  this repo's own test commands (see the Makefile and pyproject.toml).
