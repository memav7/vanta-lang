"""Golden RC2 artifact migration; no Git checkout is needed at test time."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from vanta.bytecode import compile_source
from vanta.embed import Program

ROOT = Path(__file__).resolve().parents[1]
VM = ROOT / "runtime/build/vvm"
LIB = ROOT / "runtime/build" / ("libvanta_embed.dylib" if sys.platform == "darwin" else "libvanta_embed.so")
FIXTURES = ROOT / "tests/fixtures/rc2"


@unittest.skipUnless(VM.is_file(), "build native runtime")
class Compatibility(unittest.TestCase):
    def test_rc2_artifact_outputs_and_current_compiler(self):
        with tempfile.TemporaryDirectory() as td:
            for artifact in sorted(FIXTURES.glob("*.vbc")):
                with self.subTest(artifact=artifact.name):
                    expected = artifact.with_suffix(".stdout.txt").read_bytes()
                    self.assertTrue(artifact.read_bytes().startswith(b"VANTA-BC 2\n"))
                    source = ROOT / "examples" / (artifact.stem + ".vanta")
                    current = Path(td) / artifact.name
                    current.write_text(compile_source(source.read_text(encoding="utf-8")), encoding="utf-8")
                    self.assertTrue(current.read_bytes().startswith(b"VANTA-BC 3\n"))
                    for path in (artifact, current):
                        result = subprocess.run([str(VM), "run", str(path)], capture_output=True, timeout=10)
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(result.stdout, expected)

    @unittest.skipUnless(LIB.is_file(), "build native embed")
    def test_old_bytecode_scalar_abi(self):
        with Program((FIXTURES / "embedding.vbc").read_bytes(), library=LIB) as program:
            self.assertEqual(program.invoke("add", 19, 23).value, 42)
            self.assertEqual(program.invoke("add", 19, 23, timeout_ms=1000).value, 42)
