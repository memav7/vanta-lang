import json
import contextlib
import io
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from vanta.supply import atomic_json, audit, patch_plan, read_json, sbom, verify_signed_json, validate_advisory_freshness

class SupplyTests(unittest.TestCase):
    def test_sbom_hashes_sources(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "main.vanta").write_text("fn main() {}")
            (root / "vanta.sbom.cdx.json").write_text("{}")
            result = sbom(root)
            self.assertEqual(result["bomFormat"], "CycloneDX")
            self.assertNotIn("vanta.sbom.cdx.json", [x["name"] for x in result["components"]])
            item = next(x for x in result["components"] if x["name"] == "main.vanta")
            self.assertEqual(len(item["hashes"][0]["content"]), 64)

    def test_supplied_exact_match_is_not_clean_claim(self):
        bom = {"components": [{"type":"library","name":"Example_pkg","version":"1.0","purl":"pkg:pypi/example-pkg@1.0"}]}
        feed = {"schema":"vanta-advisories-1","source":"synthetic test dataset","advisories":[{"id":"TEST-1","package":"example-pkg","affected":["1.0"],"fixed":"1.1","severity":"high"}]}
        report = audit(bom, feed)
        self.assertEqual(report["match_count"], 1)
        self.assertEqual(patch_plan(report)["proposals"][0]["candidate"], "1.1")
        self.assertEqual(patch_plan(report)["status"], "PLAN_ONLY")

    def test_conflicting_fixes_require_manual_review(self):
        report = {"findings":[{"package":"p","installed":"1","fixed":"2"},{"package":"p","installed":"1","fixed":None}]}
        self.assertIsNone(patch_plan(report)["proposals"][0]["candidate"])

    def test_json_roundtrip_and_duplicate_rejection(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t)/"data.json"
            atomic_json(p, {"a":1})
            self.assertEqual(read_json(p), {"a":1})
            p.write_text('{"a":1,"a":2}')
            with self.assertRaises(ValueError):
                read_json(p)
            for content in ('{"a":NaN}', '{"a":Infinity}', '{"a":-Infinity}', '{"a":1e999}'):
                p.write_text(content)
                with self.assertRaisesRegex(ValueError, "non-finite"):
                    read_json(p)

    def test_advisory_freshness(self):
        now = datetime(2026, 12, 24, tzinfo=timezone.utc)
        feed = {"schema":"vanta-advisories-1", "as_of":"2026-12-23T00:00:00Z", "advisories":[]}
        self.assertEqual(validate_advisory_freshness(feed,max_age_days=1,now=now), now-timedelta(days=1))
        for timestamp in ("2026-12-22T23:59:59Z", "2026-12-24T00:00:01Z", "2026-12-23", None):
            with self.subTest(timestamp=timestamp), self.assertRaises(ValueError):
                validate_advisory_freshness(dict(feed, as_of=timestamp), max_age_days=1, now=now)
        for value in (0, 31, True):
            with self.assertRaises(ValueError):
                validate_advisory_freshness(feed,max_age_days=value,now=now)

    def test_freshness_cli_requires_signature_and_preserves_legacy(self):
        from vanta.__main__ import main
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        except ImportError:
            self.skipTest("optional cryptography unavailable")
        with tempfile.TemporaryDirectory() as t:
            root = Path(t); advisory = root / "feed.json"; bom = root / "bom.json"
            sig = root / "feed.sig"; pub = root / "public.pem"
            key = Ed25519PrivateKey.generate()
            pub.write_bytes(key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo))
            atomic_json(bom, {"components": []})
            feed = {"schema":"vanta-advisories-1", "advisories":[]}
            atomic_json(advisory, feed)
            sig.write_bytes(key.sign(advisory.read_bytes()))
            args = ["audit", "--sbom", str(bom), "--advisories", str(advisory)]
            signed = ["--signature", str(sig), "--public-key", str(pub)]
            freshness = ["--max-advisory-age-days", "1"]
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(args + signed), 0)
                self.assertEqual(main(args + signed + freshness), 1)
                self.assertEqual(main(args + ["--allow-unsigned"] + freshness), 1)
                feed["as_of"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                atomic_json(advisory, feed)
                sig.write_bytes(key.sign(advisory.read_bytes()))
                self.assertEqual(main(args + signed + freshness), 0)

    def test_signed_advisories_reject_tampering(self):
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
            from cryptography.exceptions import InvalidSignature
        except ImportError:
            self.skipTest("optional cryptography unavailable")
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "advisory.json"; s = Path(t) / "sig"; k = Path(t) / "public.pem"
            p.write_text('{"schema":"vanta-advisories-1","advisories":[]}')
            key = Ed25519PrivateKey.generate()
            s.write_bytes(key.sign(p.read_bytes()))
            k.write_bytes(key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo))
            self.assertEqual(verify_signed_json(p,s,k)["advisories"], [])
            p.write_text('{"advisories":[]}')
            with self.assertRaises(InvalidSignature):
                verify_signed_json(p,s,k)

    def test_verified_local_patch_staging(self):
        from vanta.supply import stage_patch, sha256_file
        from zipfile import ZipFile
        try:
            import packaging
        except ImportError:
            self.skipTest("packaging optional")
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            wheel = root / "example_pkg-1.1-py3-none-any.whl"
            with ZipFile(wheel, "w") as z:
                z.writestr("example_pkg-1.1.dist-info/METADATA", "Metadata-Version: 2.1\nName: example-pkg\nVersion: 1.1\n")
            b = {"components":[{"type":"library","name":"example-pkg","version":"1.0","purl":"pkg:pypi/example-pkg@1.0"}]}
            feed = {"schema":"vanta-advisories-1","advisories":[{"id":"SYNTHETIC","package":"example-pkg","affected":["1.0"],"fixed":"1.1","artifact":{"filename":wheel.name,"sha256":sha256_file(wheel)}}]}
            result = stage_patch(b, feed, root)
            self.assertEqual(result["artifacts"][0]["version"],"1.1")
            self.assertEqual(result["status"], "STAGED_MANIFEST_ONLY")
            wheel.write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                stage_patch(b, feed, root)


class DependencyLockTests(unittest.TestCase):
    """ci/requirements.lock pins every optional dependency CI installs."""
    ROOT = Path(__file__).resolve().parents[1]
    LOCKED_EXTRAS = ("crypto", "compression", "inventory", "db-mongodb", "db-duckdb",
                     "db-postgres", "db-mysql", "db-redis")

    @staticmethod
    def normalize(name):
        import re
        return re.sub(r"[-_.]+", "-", name).lower()

    def pins(self):
        import re
        text = (self.ROOT / "ci" / "requirements.lock").read_text()
        blocks = re.split(r"\n(?=[A-Za-z0-9])", text.strip())
        pins = {}
        for block in blocks:
            match = re.match(r"([A-Za-z0-9_.-]+)==([^\s;\\]+)", block)
            self.assertIsNotNone(match, f"unpinned lock entry: {block.splitlines()[0]}")
            self.assertIn("--hash=sha256:", block, f"{match.group(1)} has no hash")
            pins[self.normalize(match.group(1))] = match.group(2)
        return pins

    def test_every_locked_extra_is_pinned_with_hashes(self):
        import re
        import tomllib
        project = tomllib.loads((self.ROOT / "pyproject.toml").read_text())
        pins = self.pins()
        extras = project["project"]["optional-dependencies"]
        for extra in self.LOCKED_EXTRAS:
            for requirement in extras[extra]:
                name = self.normalize(re.match(r"[A-Za-z0-9_.-]+", requirement).group(0))
                self.assertIn(name, pins, f"{requirement} (extra {extra}) missing from the lock")
        self.assertIn("setuptools", pins)
        self.assertEqual(project["project"]["dependencies"], [])
