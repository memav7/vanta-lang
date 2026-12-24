"""Offline supply-chain inventory and reviewable, signed remediation plans.

An inventory is not a vulnerability verdict. Advisory inputs must be authenticated
out of band or with verify_signed_json. No downloading or deployment occurs here.
"""
from __future__ import annotations

import hashlib
import importlib.metadata as metadata
import json
import math
import os
from pathlib import Path
import platform
import re
import stat
import sys
import tempfile
from typing import Any
from urllib.parse import quote
from datetime import datetime, timedelta, timezone
from . import __version__

NAME = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")
VERSION = re.compile(r"^[0-9][a-zA-Z0-9.\-+!]*$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
MAX_INPUT = 4 * 1024 * 1024


def canonical_name(value: str) -> str:
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise ValueError("invalid package name")
    return re.sub(r"[-_.]+", "-", value).lower()


def sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _strict_json(raw: bytes) -> Any:
    def pairs(items):
        result = {}
        for k, v in items:
            if k in result:
                raise ValueError("duplicate JSON key")
            result[k] = v
        return result
    def finite(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("non-finite JSON number")
        return number
    def invalid_constant(_):
        raise ValueError("non-finite JSON constant")
    return json.loads(raw, object_pairs_hook=pairs, parse_float=finite,
                      parse_constant=invalid_constant)


def _read_bounded(path: Path, limit: int, label: str) -> bytes:
    """Read a bounded, immutable regular-file snapshot; no final symlink on POSIX."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        metadata = os.fstat(stream.fileno())
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError(f"{label} must be a regular file")
        if metadata.st_size > limit:
            raise ValueError(f"{label} exceeds limit")
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f"{label} exceeds limit")
    return raw


def read_json(path: Path) -> Any:
    raw = _read_bounded(path, MAX_INPUT, "JSON input")
    return _strict_json(raw)


def atomic_json(path: Path, data: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, indent=2, sort_keys=True, allow_nan=False) + "\n"
    fd, temp = tempfile.mkstemp(prefix=".vanta-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def verify_signed_json(path: Path, signature: Path, public_key: Path) -> Any:
    """Verify an Ed25519 signature over exact JSON bytes using an external trust root."""
    try:
        from cryptography.hazmat.primitives.serialization import load_pem_public_key
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError as exc:
        raise RuntimeError("cryptography is required for signed advisory verification") from exc
    raw = _read_bounded(path, MAX_INPUT, "signed input")
    key_bytes = _read_bounded(public_key, 8192, "public key")
    key = load_pem_public_key(key_bytes)
    if not isinstance(key, Ed25519PublicKey):
        raise ValueError("only Ed25519 trust roots supported")
    sig = _read_bounded(signature, 64, "Ed25519 signature")
    if len(sig) != 64:
        raise ValueError("invalid Ed25519 signature size")
    key.verify(sig, raw)
    # Parse the same immutable bytes, not a second read of the path.
    return _strict_json(raw)


def validate_advisory_freshness(feed: dict, *, max_age_days: int,
                                now: datetime | None = None) -> datetime:
    """Check explicit UTC timestamp freshness after signature verification.

    The trusted clock and maximum age are operator policy, not authenticity
    evidence. Feed producers must publish an RFC3339 UTC seconds timestamp.
    Older but still fresh signed feeds can be replayed within the age window;
    persistent anti-rollback state belongs to the deployment system.
    """
    if type(max_age_days) is not int or not 1 <= max_age_days <= 30:
        raise ValueError("advisory maximum age must be 1–30 days")
    if not isinstance(feed, dict) or feed.get("schema") != "vanta-advisories-1":
        raise ValueError("invalid advisory dataset")
    timestamp = feed.get("as_of")
    if (not isinstance(timestamp, str) or not
            re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", timestamp)):
        raise ValueError("advisory timestamp must be UTC RFC3339 with second precision")
    as_of = datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc) if now is None else now
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("trusted clock must be timezone-aware")
    age = now - as_of
    if age < timedelta(0) or age > timedelta(days=max_age_days):
        raise ValueError("advisory timestamp is in the future or too old")
    return as_of


def sbom(root: Path) -> dict:
    """CycloneDX 1.5 source inventory + observed Python runtime/dependency metadata.

    Python dependencies are the project's named optional dependency and its
    recorded transitive requirements. Container/OS binaries are not inspected.
    """
    root = root.resolve()
    components = []
    paths = [p for p in root.rglob("*") if p.is_file() and not p.is_symlink()
             and p.name != "vanta.sbom.cdx.json"
             and not any((part.startswith(".") and part != ".github") or part in ("__pycache__", "dist", "build", ".venv") for part in p.relative_to(root).parts)
             and (p.suffix in (".py", ".vanta", ".md", ".toml", ".txt", ".json", ".yaml", ".yml", ".c", ".h", ".cpp", ".hpp", ".sh", ".vbc", ".rs", ".jsonl") or p.name == "Makefile")]
    for p in sorted(paths):
        rel = p.relative_to(root).as_posix()
        components.append({"type": "file", "name": rel, "bom-ref": "file:" + rel,
                           "hashes": [{"alg": "SHA-256", "content": sha256_file(p)}]})
    components.append({"type": "platform", "name": "CPython", "version": platform.python_version(), "bom-ref": "runtime:cpython"})
    # Use metadata only: do not import dependencies or resolve/install packages.
    queue = ["cryptography","zstandard","psycopg","psycopg-binary","pymysql","clickhouse-driver","duckdb","pyodbc","oracledb","databricks-sql-connector","redis","pymongo"]
    seen = set()
    dependency_graph = [{"ref": f"vanta:{__version__}", "dependsOn": ["runtime:cpython"]}]
    observed = []
    while queue:
        name = canonical_name(queue.pop(0))
        if name in seen:
            continue
        if len(seen) >= 100:
            raise ValueError("dependency inventory limit exceeded")
        seen.add(name)
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        version = dist.version
        ref = f"pkg:pypi/{quote(name)}@{quote(version)}"
        observed.append(ref)
        components.append({"type": "library", "name": name, "version": version,
                           "purl": ref, "bom-ref": ref})
        # Include only active requirements. If packaging is absent, report no
        # transitive graph rather than claiming full coverage.
        children = []
        try:
            from packaging.requirements import Requirement
            for item in dist.requires or []:
                req = Requirement(item)
                if req.marker is not None and not req.marker.evaluate({"extra": ""}):
                    continue
                dep_name = canonical_name(req.name)
                try:
                    dep_version = metadata.version(dep_name)
                except metadata.PackageNotFoundError:
                    continue
                queue.append(dep_name)
                children.append(f"pkg:pypi/{quote(dep_name)}@{quote(dep_version)}")
        except ImportError:
            pass
        dependency_graph.append({"ref": ref, "dependsOn": sorted(set(children))})
    dependency_graph[0]["dependsOn"] += [c["bom-ref"] for c in components if c["type"] == "file"]
    dependency_graph[0]["dependsOn"] += [x for x in observed if x.startswith(("pkg:pypi/cryptography@","pkg:pypi/zstandard@"))]
    return {"bomFormat": "CycloneDX", "specVersion": "1.5", "version": 1,
            "metadata": {"component": {"type": "application", "name": "vanta", "version": __version__, "bom-ref": f"vanta:{__version__}"},
                         "properties": [{"name": "vanta:inventory:scope", "value": "source files and observed optional Python dependency metadata; not a final container or complete runtime SBOM"}, {"name": "vanta:build:native-dependencies", "value": "zlib development library for VVM/AOT; libzstd development library for VVM/embedding and Zstandard AOT/full tests; OpenSSL development libraries for TLS transport full tests; linked binary versions not measured by this source inventory"}]},
            "components": components, "dependencies": dependency_graph}


def audit(bom: dict, feed: dict) -> dict:
    """Match exact affected versions from an explicit supplied advisory dataset.

    This is deliberately not a general CVE range evaluator. Unknown coverage
    remains unknown, and the timestamp/source must be evaluated by an operator.
    """
    if feed.get("schema") != "vanta-advisories-1" or not isinstance(feed.get("advisories"), list):
        raise ValueError("invalid advisory dataset")
    entries = feed["advisories"]
    findings = []
    # A proposed upgrade must not itself be listed by any other advisory.
    listed: dict[str, set[str]] = {}
    for advisory in entries:
        versions = advisory.get("affected")
        if isinstance(versions, list):
            listed.setdefault(canonical_name(advisory["package"]), set()).update(
                v for v in versions if isinstance(v, str))
    for advisory in entries:
        name = canonical_name(advisory["package"])
        affected = advisory["affected"]
        if not isinstance(affected, list) or not all(isinstance(v, str) and VERSION.fullmatch(v) for v in affected):
            raise ValueError("affected must enumerate exact versions")
        fixed = advisory.get("fixed")
        if fixed is not None and (not isinstance(fixed, str) or not VERSION.fullmatch(fixed) or fixed in affected):
            raise ValueError("invalid fixed version")
        for component in bom.get("components", []):
            if component.get("type") != "library" or not str(component.get("purl", "")).startswith("pkg:pypi/"):
                continue
            if canonical_name(component["name"]) == name and component.get("version") in affected:
                findings.append({"id": str(advisory["id"]), "package": name,
                                 "installed": component["version"], "fixed": fixed,
                                 "severity": str(advisory.get("severity", "unknown")),
                                 "known_exploited": advisory.get("known_exploited") is True,
                                 "fixed_also_affected": fixed in listed.get(name, ())})
    return {"schema": "vanta-audit-1", "dataset": feed.get("source", "unspecified"),
            "dataset_as_of": feed.get("as_of", "unknown"), "match_count": len(findings),
            "findings": findings,
            "coverage": "exact version matches in supplied dataset only; no clean verdict or reachability claim"}


def patch_plan(report: dict) -> dict:
    changes = {}
    for finding in report["findings"]:
        key = (finding["package"], finding["installed"])
        if not finding["fixed"] or finding.get("fixed_also_affected"):
            changes.setdefault(key, set()).add(None)
        else:
            changes.setdefault(key, set()).add(finding["fixed"])
    proposals = []
    for (name, installed), candidates in sorted(changes.items()):
        safe_candidate = next(iter(candidates)) if len(candidates) == 1 and None not in candidates else None
        proposals.append({"package": name, "installed": installed, "candidate": safe_candidate,
                          "action": "review verified upgrade" if safe_candidate else "manual investigation",
                          "requires": ["authenticate advisory and package", "resolve full graph", "lock hashes",
                                       "rebuild isolated artifact", "test", "rescan", "sign", "approve rollout"]})
    return {"schema": "vanta-patch-plan-1", "proposals": proposals,
            "status": "PLAN_ONLY", "note": "No downloads, dependency modifications, code execution or deployment performed."}


def stage_patch(bom: dict, feed: dict, wheelhouse: Path) -> dict:
    """Prepare a hash-pinned, locally verified patch lock; no package execution.

    Caller must first authenticate the feed. The feed must explicitly authorize
    wheel filename and SHA-256 for the candidate version. Only a new staging
    manifest is returned; the existing environment/lock is never modified.
    Full dependency resolution and real isolated installation/testing remain
    the responsibility of the trusted deployment system.
    """
    from email.parser import BytesParser
    from io import BytesIO
    from zipfile import ZipFile
    try:
        from packaging.version import Version
        from packaging.utils import parse_wheel_filename
    except ImportError as exc:
        raise RuntimeError("packaging is required for patch staging") from exc
    plan = patch_plan(audit(bom, feed))
    if not plan["proposals"]:
        raise ValueError("no matching advisories to stage")
    artifacts = []
    for proposal in plan["proposals"]:
        name, old, new = proposal["package"], proposal["installed"], proposal["candidate"]
        if new is None or Version(new) <= Version(old):
            raise ValueError("no unambiguous upgrade candidate")
        applicable = [a for a in feed["advisories"] if canonical_name(a["package"]) == name
                      and old in a["affected"] and a.get("fixed") == new]
        approved = [a.get("artifact") for a in applicable]
        if not approved or not isinstance(approved[0], dict) or any(x != approved[0] for x in approved):
            raise ValueError("no consistent approved artifact in signed feed")
        file = approved[0].get("filename")
        digest = approved[0].get("sha256")
        if not isinstance(file, str) or not NAME.fullmatch(file) or not file.endswith(".whl"):
            raise ValueError("only approved local wheel basenames supported")
        if not isinstance(digest, str) or not SHA256.fullmatch(digest):
            raise ValueError("approved SHA-256 required")
        wheel_name, wheel_version, _, _ = parse_wheel_filename(file)
        if canonical_name(wheel_name) != name or wheel_version != Version(new):
            raise ValueError("approved wheel filename disagrees with proposed patch")
        path = wheelhouse / file
        if path.is_symlink() or not path.is_file():
            raise ValueError("approved wheel missing or symlinked")
        # Read a bounded immutable snapshot; even a concurrent write between
        # hash verification and ZIP inspection cannot alter inspected bytes.
        # O_NOFOLLOW where available also prevents a final symlink swap.
        raw = _read_bounded(path, 128 * 1024 * 1024, "wheel staging input")
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("wheel hash mismatch")
        with ZipFile(BytesIO(raw)) as wheel:
            metadata_files = [info for info in wheel.infolist() if info.filename.endswith(".dist-info/METADATA")]
            if len(metadata_files) != 1 or metadata_files[0].file_size > MAX_INPUT:
                raise ValueError("invalid wheel metadata")
            with wheel.open(metadata_files[0]) as metadata_stream:
                raw_metadata = metadata_stream.read(MAX_INPUT + 1)
            if len(raw_metadata) > MAX_INPUT:
                raise ValueError("wheel metadata exceeds limit")
            result = BytesParser().parsebytes(raw_metadata)
            if len(result.get_all("Name", [])) != 1 or len(result.get_all("Version", [])) != 1:
                raise ValueError("wheel metadata must have exactly one Name and Version")
            if canonical_name(result["Name"]) != name or Version(result["Version"]) != Version(new):
                raise ValueError("wheel metadata disagrees with proposed patch")
            requirements = result.get_all("Requires-Dist", [])
        artifacts.append({"name":name,"old":old,"version":new,"wheel":file,"sha256":digest,
                          "requires_dist":requirements})
    return {"schema":"vanta-stage-1","status":"STAGED_MANIFEST_ONLY","artifacts":artifacts,
            "required_next":"Resolve full graph and compatibility; verify hashes again before isolated installation; build/test/rescan/sign; deploy under operator policy."}
