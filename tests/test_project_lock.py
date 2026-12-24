import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from vanta.__main__ import main
from vanta.lang import VantaError
from vanta.project import load_project, write_project_lock


class ProjectLockTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.entry = self.root / "main.vanta"
        self.lib = self.root / "lib.vanta"
        self.lib.write_text("fn helper() -> Int { return 7; }\n")
        self.entry.write_text('import "lib.vanta";\nfn main() -> Int { return helper(); }\n')
        self.lock = self.root / "project.json"

    def test_reproducible_and_tamper_detection(self):
        manifest = write_project_lock(self.entry, self.lock)
        self.assertEqual([m["path"] for m in manifest["modules"]], ["lib.vanta", "main.vanta"])
        first = self.lock.read_bytes()
        write_project_lock(self.entry, self.lock)
        self.assertEqual(first, self.lock.read_bytes())
        self.assertEqual(load_project(self.entry, lock=self.lock), load_project(self.entry))
        self.lib.write_text("fn helper() -> Int { return 8; }\n")
        with self.assertRaisesRegex(VantaError, "source changed"):
            load_project(self.entry, lock=self.lock)

    def test_invalid_lock(self):
        manifest = write_project_lock(self.entry, self.lock)
        manifest["modules"][0]["bytes"] = True
        self.lock.write_text(json.dumps(manifest))
        with self.assertRaises(VantaError):
            load_project(self.entry, lock=self.lock)
        self.lock.write_text('{"schema":"a","schema":"b"}')
        with self.assertRaises(VantaError):
            load_project(self.entry, lock=self.lock)

    def test_escape_and_overwrite(self):
        with self.assertRaises(VantaError):
            write_project_lock(self.entry, self.lib)
        with tempfile.TemporaryDirectory() as other:
            outside = Path(other) / "other.vanta"
            outside.write_text("fn other() -> Int { return 0; }")
            self.lib.unlink()
            self.lib.symlink_to(outside)
            with self.assertRaisesRegex(VantaError, "outside"):
                write_project_lock(self.entry, self.lock)

    def test_cli(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["lock", str(self.entry), "-o", str(self.lock)]), 0)
            self.assertEqual(main(["check", str(self.entry), "--locked", str(self.lock)]), 0)
            self.lib.write_text("fn helper() -> Int { return 8; }\n")
            self.assertEqual(main(["check", str(self.entry), "--locked", str(self.lock)]), 1)


if __name__ == "__main__":
    unittest.main()
