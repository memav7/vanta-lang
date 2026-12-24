"""Offline, detached source-release manifest generation and verification.

The operator supplies an independently trusted Ed25519 public key and the
expected release identity. The entire ZIP is verified before inspecting its
bounded contents. This module never extracts, installs or executes a release.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import stat
import sys
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

from .supply import SHA256, _read_bounded, atomic_json, verify_signed_json

SCHEMA = "vanta-source-release-1"
MAX_ARCHIVE = 32 * 1024 * 1024
MAX_EXPANDED = 128 * 1024 * 1024
MAX_FILE = 16 * 1024 * 1024
MAX_ENTRIES = 4096
VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:-rc[1-9][0-9]*)?")
COMMIT = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
SEGMENT = re.compile(r"[A-Za-z0-9_.-]+")
WINDOWS_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])", re.IGNORECASE)


def _identity(version: str, commit: str) -> None:
    if not isinstance(version, str) or len(version) > 64 or not VERSION.fullmatch(version):
        raise ValueError("invalid release version; expected MAJOR.MINOR.PATCH or MAJOR.MINOR.PATCH-rcN")
    if not isinstance(commit, str) or not COMMIT.fullmatch(commit):
        raise ValueError("expected full lowercase Git commit object ID")


def _safe_name(name: str) -> None:
    # Conservative portable subset; reject ambiguous Windows and POSIX paths.
    if len(name) > 512 or not name.startswith("vanta/"):
        raise ValueError("archive paths must be under vanta/")
    for segment in name.removesuffix("/").split("/"):
        if (len(segment) > 200 or not SEGMENT.fullmatch(segment) or segment in (".", "..")
                or segment.endswith(".") or WINDOWS_DEVICE.fullmatch(segment.split(".")[0])):
            raise ValueError("unsafe or nonportable archive path")


def _archive_bytes(path: Path) -> bytes:
    content = _read_bounded(path, MAX_ARCHIVE, "source archive")
    if not content:
        raise ValueError("source archive is empty")
    return content


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _describe_archive(raw: bytes, commit: str) -> list[dict]:
    files: list[dict] = []
    # Include implicit directories in a case-insensitive index to catch a name
    # collision such as vanta/A/x.py versus vanta/a/y.py on case-insensitive OSes.
    names: dict[str, tuple[str, bool]] = {}
    explicit: set[str] = set()
    expanded = 0

    def remember(name: str, directory: bool) -> None:
        target = name.casefold()
        old = names.setdefault(target, (name, directory))
        if old != (name, directory):
            raise ValueError("archive contains case-colliding paths or file/directory conflicts")

    with ZipFile(io.BytesIO(raw)) as archive:
        if archive.comment != commit.encode("ascii"):
            raise ValueError("archive Git commit comment does not match release commit")
        members = archive.infolist()
        if not members or len(members) > MAX_ENTRIES:
            raise ValueError("archive entry count exceeds limit or is empty")
        for item in members:
            # orig_filename retains a possible NUL discarded by ZipInfo.filename.
            name = item.orig_filename
            _safe_name(name)
            if item.filename != name:
                raise ValueError("ambiguous archive filename")
            directory = item.is_dir()
            normalized = name.removesuffix("/")
            if normalized in explicit:
                raise ValueError("duplicate archive entry")
            explicit.add(normalized)
            remember(normalized, directory)
            parts = normalized.split("/")
            for i in range(1, len(parts)):
                remember("/".join(parts[:i]), True)

            # Reject links, devices and other special members even if their
            # names happen to look like plain source files. Git ZIP archives
            # also use DOS metadata (mode zero) for many ordinary files.
            mode = item.external_attr >> 16
            kind = stat.S_IFMT(mode)
            if kind not in (0, stat.S_IFDIR if directory else stat.S_IFREG) or mode & 0o7000:
                raise ValueError("archive contains a special or privileged file")
            if not directory and item.external_attr & 0x10:
                raise ValueError("archive directory metadata disagrees with filename")
            if item.flag_bits & 1 or item.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
                raise ValueError("encrypted or unsupported archive member")
            if directory and item.file_size != 0:
                raise ValueError("archive directory has unexpected payload")
            if item.file_size > MAX_FILE or expanded + item.file_size > MAX_EXPANDED:
                raise ValueError("archive expanded size exceeds limit")
            expanded += item.file_size
            digest = hashlib.sha256()
            count = 0
            with archive.open(item) as stream:
                while True:
                    chunk = stream.read(256 * 1024)
                    if not chunk:
                        break
                    count += len(chunk)
                    if count > item.file_size or count > MAX_FILE:
                        raise ValueError("archive member expanded size exceeds limit")
                    digest.update(chunk)
            if count != item.file_size:
                raise ValueError("archive member size disagrees with metadata")
            if not directory:
                files.append({"path": name, "size": count, "sha256": digest.hexdigest()})
    if not files:
        raise ValueError("archive contains no source files")
    return sorted(files, key=lambda entry: entry["path"])


def _manifest(raw: bytes, version: str, commit: str) -> dict:
    _identity(version, commit)
    return {"schema": SCHEMA, "version": version, "git_commit": commit,
            "archive": {"format": "zip", "size": len(raw), "sha256": _sha(raw)},
            "files": _describe_archive(raw, commit)}


def source_manifest(archive: Path, version: str, commit: str) -> dict:
    """Describe exact source archive bytes; sign the emitted JSON externally."""
    return _manifest(_archive_bytes(archive), version, commit)


def verify_release(archive: Path, manifest: Path, signature: Path, public_key: Path,
                   expected_version: str, expected_commit: str | None = None) -> dict:
    """Verify signed release metadata and exact archive bytes without extraction.

    Exact expected version is mandatory to prevent accepting a superseded
    signed version. The caller must manage the trusted key and release policy.
    A ZIP's Git comment is not independently proof of a source checkout.
    """
    signed = verify_signed_json(manifest, signature, public_key)
    if not isinstance(signed, dict) or signed.get("schema") != SCHEMA:
        raise ValueError("invalid source release manifest schema")
    version, commit = signed.get("version"), signed.get("git_commit")
    _identity(version, commit)
    if expected_version != version:
        raise ValueError("signed version differs from explicitly expected release")
    if expected_commit is not None and expected_commit != commit:
        raise ValueError("signed commit differs from explicitly expected release")
    info = signed.get("archive")
    if (not isinstance(info, dict) or info.get("format") != "zip" or
            type(info.get("size")) is not int or not (0 < info["size"] <= MAX_ARCHIVE) or
            not isinstance(info.get("sha256"), str) or not SHA256.fullmatch(info["sha256"])):
        raise ValueError("invalid signed archive metadata")
    raw = _archive_bytes(archive)
    if len(raw) != info["size"] or _sha(raw) != info["sha256"]:
        raise ValueError("release archive size or hash mismatch")
    computed = _manifest(raw, version, commit)
    # Encoding comparison distinguishes JSON bools/numbers, and rejects extra
    # fields, duplicates (already rejected by the signed parser) or wrong lists.
    canonical = lambda x: json.dumps(x, sort_keys=True, allow_nan=False, separators=(",", ":"))
    if canonical(computed) != canonical(signed):
        raise ValueError("signed archive member list does not match exact contents")
    return computed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    generate = sub.add_parser("manifest", help="generate deterministic detached source manifest")
    generate.add_argument("--archive", type=Path, required=True)
    generate.add_argument("--version", required=True)
    generate.add_argument("--commit", required=True)
    generate.add_argument("--output", type=Path, required=True)
    verify = sub.add_parser("verify", help="verify signed source release against external trust root")
    verify.add_argument("--archive", type=Path, required=True)
    verify.add_argument("--manifest", type=Path, required=True)
    verify.add_argument("--signature", type=Path, required=True)
    verify.add_argument("--public-key", type=Path, required=True)
    verify.add_argument("--expected-version", required=True)
    verify.add_argument("--expected-commit")
    args = parser.parse_args(argv)
    try:
        if args.command == "manifest":
            if args.archive.resolve() == args.output.resolve():
                raise ValueError("manifest output must differ from archive")
            result = source_manifest(args.archive, args.version, args.commit)
            atomic_json(args.output, result)
            print(f"Wrote UNSIGNED manifest for {result['version']}: {len(result['files'])} files")
        else:
            result = verify_release(args.archive, args.manifest, args.signature, args.public_key,
                                    args.expected_version, args.expected_commit)
            print(f"Verified signed release {result['version']} commit {result['git_commit']}: {len(result['files'])} files")
        return 0
    except (OSError, ValueError, RuntimeError, BadZipFile, UnicodeError) as error:
        print(f"Release verification/generation failed: {error}", file=sys.stderr)
        return 1
    except Exception as error:
        # Optional provider signature failures (e.g. InvalidSignature) can lack
        # a useful error message. Do not echo attacker-controlled archive data.
        print(f"Release verification/generation failed: {type(error).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
