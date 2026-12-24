# 1.3 development slice: local project integrity

```sh
python3 -m vanta lock examples/hello.vanta -o project.json
python3 -m vanta check examples/hello.vanta --locked project.json
```

The lock records UTF-8 source paths, lengths and SHA-256 hashes for the transitive
import graph, plus the combined compiler input hash. The checker, interpreter,
compiler, AOT and test command can require the manifest. Missing, changed or
additional modules and malformed manifests fail closed. Paths are confined to
the operator-selected project directory; the tree and lock location must be
operator-controlled. The manifest is unsigned; it is not package provenance,
authentication, a remote registry, or protection against an adversary who
changes both source and lock. It does not resolve dependency versions.
