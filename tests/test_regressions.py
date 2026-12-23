import dataclasses
import pathlib
import tempfile
import unittest
from unittest import mock

from vanta import security, supply
from vanta.lang import check
from vanta.nosql import NoSQLProfile, NoSQLRegistry
from vanta.database import DatabaseError
from vanta.project import load_project
from vanta.tooling import format_source


class Regressions(unittest.TestCase):
    def test_patch_never_proposes_listed_version(self):
        bom = {"components": [{"type": "library", "name": "x", "version": "1.0",
                               "purl": "pkg:pypi/x@1.0"}]}
        feed = {"schema": "vanta-advisories-1", "advisories": [
            {"id": "A", "package": "x", "affected": ["1.0"], "fixed": "1.1"},
            {"id": "B", "package": "x", "affected": ["1.1"], "fixed": "1.2"}]}
        plan = supply.patch_plan(supply.audit(bom, feed))
        self.assertIsNone(plan["proposals"][0]["candidate"])

    def test_mongo_int64(self):
        try:
            from bson.int64 import Int64
        except ImportError:
            self.skipTest("optional pymongo not installed")

        class Client:
            def __getitem__(self, _):
                return {"c": self}

            def find_one(self, *a, **k):
                return {"n": Int64(2**40)}

            def close(self):
                pass

        r = NoSQLRegistry(lambda _: {"user": "u", "password": "p"},
                          mongo_factory=lambda *_: Client())
        r.add_profile(NoSQLProfile("m", "mongodb", "db.example.com", 0, "cred", "d"))
        r.register_mongo_find_one("m", "get", "c", "id", int, (("n", int),))
        out = r.mongo_find_one("m", "get", 1)
        self.assertEqual(out, (2**40,))
        self.assertIs(type(out[0]), int)

    def test_formatter_multiple_closers(self):
        out = format_source("fn f(){\nif true {\nif true {\n} }\nreturn;\n}\n")
        self.assertIn("\n    } }\n", out)

    def test_hash_comment_after_import(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / "a.vanta").write_text("fn a(){}\n")
            (root / "m.vanta").write_text('import "a.vanta"; # note\nfn main(){a();}\n')
            check(load_project(root / "m.vanta"))

    def test_head_allows_large_content_length(self):
        policy = security.NetworkPolicy({"s": security.ServiceRule(
            "api.example.com", methods=frozenset({"HEAD"}))})
        client = security.SecureHttpClient(policy, max_response=10)
        response = mock.Mock(status=200)
        response.getheader.return_value = "identity"
        response.headers.get_all.side_effect = lambda n, d: ["999"] if n == "Content-Length" else d
        response.read.return_value = b""
        with mock.patch.object(security, "resolve_public", return_value=("93.184.216.34",)), \
             mock.patch.object(security, "_PinnedHTTPSConnection") as conn:
            conn.return_value.getresponse.return_value = response
            self.assertEqual(client.request(policy.approve("s", "/", "HEAD")).status, 200)

    def test_http_length_negative_cases(self):
        policy = security.NetworkPolicy({"s": security.ServiceRule(
            "api.example.com", methods=frozenset({"HEAD", "GET"}))})
        client = security.SecureHttpClient(policy, max_response=10)
        for method, lengths, transfer, body in [
                ("GET", ["999"], [], b""),
                ("HEAD", ["2", "2"], [], b""),
                ("HEAD", ["2"], ["chunked"], b""),
                ("HEAD", ["²"], [], b""),
                ("HEAD", ["-1"], [], b""),
                ("HEAD", ["999"], [], b"x"*11)]:
            with self.subTest(method=method, lengths=lengths, transfer=transfer):
                response = mock.Mock(status=200)
                response.getheader.return_value = "identity"
                response.headers.get_all.side_effect = lambda n, d: (
                    lengths if n == "Content-Length" else transfer if n == "Transfer-Encoding" else d)
                response.read.return_value = body
                with mock.patch.object(security, "resolve_public", return_value=("93.184.216.34",)), \
                     mock.patch.object(security, "_PinnedHTTPSConnection") as conn:
                    conn.return_value.getresponse.return_value = response
                    with self.assertRaises(security.SecurityError):
                        client.request(policy.approve("s", "/", method))

    def test_mongo_rejects_spoofed_int64(self):
        class Fake(int):
            __module__ = "bson.int64"
        class Client:
            def __getitem__(self, _):
                return {"c": self}
            def find_one(self, *a, **k):
                return {"n": Fake(42)}
            def close(self):
                pass
        r = NoSQLRegistry(lambda _: {"user": "u", "password": "p"},
                          mongo_factory=lambda *_: Client())
        r.add_profile(NoSQLProfile("m", "mongodb", "db.example.com", 0, "cred", "d"))
        r.register_mongo_find_one("m", "get", "c", "id", int, (("n", int),))
        with self.assertRaises(DatabaseError):
            r.mongo_find_one("m", "get", 1)

    def test_non_ascii_attestation_is_policy_error(self):
        uploads = security.SecureUploads(security.UploadPolicy(), b"k" * 32,
                                         lambda *_: security.ScanVerdict.CLEAN)
        good = uploads.process("a.json", "application/json", b"{}")
        with self.assertRaises(security.SecurityError):
            uploads.verify(dataclasses.replace(good, attestation="é"))


if __name__ == "__main__":
    unittest.main()
