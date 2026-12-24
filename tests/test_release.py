"""Detached release verification: reject attacker-controlled archive metadata."""
import contextlib
import io
import json
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from vanta.release import source_manifest, verify_release, main
from vanta.supply import atomic_json


COMMIT = "a" * 40
RELEASE = "1.0.0"


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.root = Path(self.work.name)
        self.archive = self.root / "source.zip"
        self.manifest = self.root / "manifest.json"
        self.signature = self.root / "manifest.sig"
        self.public = self.root / "public.pem"

    def pack(self, entries, commit=COMMIT):
        with ZipFile(self.archive, "w", compression=ZIP_DEFLATED) as archive:
            archive.comment = commit.encode("ascii")
            for name, body in entries:
                archive.writestr(name, body)

    def valid(self):
        self.pack([("vanta/", b""), ("vanta/z.txt", b"last"),
                   ("vanta/a.py", b"print(1)\n")])
        return source_manifest(self.archive, RELEASE, COMMIT)

    def sign(self, data):
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        except ImportError:
            self.skipTest("optional cryptography unavailable")
        key = Ed25519PrivateKey.generate()
        atomic_json(self.manifest, data)
        self.signature.write_bytes(key.sign(self.manifest.read_bytes()))
        self.public.write_bytes(key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo))

    def verify(self, version=RELEASE, commit=COMMIT):
        return verify_release(self.archive, self.manifest, self.signature, self.public, version, commit)

    def test_deterministic_manifest_and_cli(self):
        value = self.valid()
        self.assertEqual(value, source_manifest(self.archive, RELEASE, COMMIT))
        self.assertEqual([entry["path"] for entry in value["files"]], ["vanta/a.py", "vanta/z.txt"])
        self.assertEqual(value["files"][0]["size"], 9)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["manifest", "--archive", str(self.archive), "--version", RELEASE,
                                   "--commit", COMMIT, "--output", str(self.manifest)]), 0)
        self.assertEqual(json.loads(self.manifest.read_text()), value)
        self.sign(value)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["verify", "--archive", str(self.archive), "--manifest", str(self.manifest),
                                   "--signature", str(self.signature), "--public-key", str(self.public),
                                   "--expected-version", RELEASE, "--expected-commit", COMMIT]), 0)

    def test_signature_and_version_commit_pinning(self):
        value = self.valid()
        self.sign(value)
        self.assertEqual(self.verify(), value)
        with self.assertRaisesRegex(ValueError, "version differs"):
            self.verify("1.0.1")
        with self.assertRaisesRegex(ValueError, "commit differs"):
            self.verify(commit="b" * 40)
        with self.archive.open("ab") as stream:
            stream.write(b"x")
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            self.verify()
        self.valid()
        from cryptography.exceptions import InvalidSignature
        with self.manifest.open("ab") as stream:
            stream.write(b" ")
        with self.assertRaises(InvalidSignature):
            self.verify()

    def test_even_valid_signature_cannot_attest_inconsistent_member_list(self):
        value = self.valid()
        value["files"][0]["size"] += 1
        self.sign(value)
        with self.assertRaisesRegex(ValueError, "member list"):
            self.verify()

    def test_unsafe_and_ambiguous_paths(self):
        for names in (["vanta/../x"], ["vanta//x"], ["vanta/C:/x"], ["/vanta/a.py"],
                      ["vanta/CON.txt"], ["vanta/a."], ["vanta/a\\b"],
                      ["vanta/A/x", "vanta/a/y"], ["vanta/a", "vanta/a/b"]):
            with self.subTest(names=names):
                self.pack([(name, b"x") for name in names])
                with self.assertRaises(ValueError):
                    source_manifest(self.archive, RELEASE, COMMIT)
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            self.pack([("vanta/a", b"x"), ("vanta/a", b"y")])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            source_manifest(self.archive, RELEASE, COMMIT)

    def test_link_and_expansion_limits(self):
        info = ZipInfo("vanta/link")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        self.pack([(info, b"elsewhere")])
        with self.assertRaisesRegex(ValueError, "special"):
            source_manifest(self.archive, RELEASE, COMMIT)
        self.pack([("vanta/a", b"x" * 32)])
        with patch("vanta.release.MAX_FILE", 16):
            with self.assertRaisesRegex(ValueError, "expanded size"):
                source_manifest(self.archive, RELEASE, COMMIT)
        with patch("vanta.release.MAX_ARCHIVE", 16):
            with self.assertRaisesRegex(ValueError, "exceeds limit"):
                source_manifest(self.archive, RELEASE, COMMIT)

    def test_commit_comment_and_identity(self):
        self.pack([("vanta/a.py", b"data")], commit="b" * 40)
        with self.assertRaisesRegex(ValueError, "commit comment"):
            source_manifest(self.archive, RELEASE, COMMIT)
        with self.assertRaisesRegex(ValueError, "release version"):
            source_manifest(self.archive, "latest", COMMIT)


if __name__ == "__main__":
    unittest.main()
