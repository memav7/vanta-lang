"""RC5 VPK1 compatibility and benchmark validation."""
import importlib.util
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

from vanta.data import PackedInts

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("rc5_run", ROOT / "benchmarks/rc5_run.py")
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)


class BenchmarkTests(unittest.TestCase):
    def test_empirical_quantiles(self):
        self.assertEqual(bench.summary(list(range(1, 101)))["p95"], 95)
        self.assertEqual(bench.summary(list(range(1, 101)))["p99"], 99)
        self.assertEqual(bench.summary([3, 1, 2])["median"], 2)
        with self.assertRaises(ValueError):
            bench.summary([])

    def test_oracle_and_output_validation(self):
        for width in (1, 2, 4, 8):
            for n in (1, 3, 127):
                wire = bench.pack_oracle(width, n)
                parsed = PackedInts.from_wire(wire)
                self.assertEqual(parsed.width, width)
                self.assertEqual(PackedInts.from_values(list(parsed)).to_wire(), wire)
                crc = struct.unpack_from("<I", wire, 12)[0]
                self.assertEqual(bench.parse_pack(f"1.2 3.4 {len(wire)} {crc}\n", 1, (len(wire), crc)),
                                 ([1.2], [3.4]))
        with self.assertRaises(RuntimeError):
            bench.parse_pack("1 1 16 0\n", 1, (16, 1))

    @unittest.skipUnless(sys.platform.startswith(("linux", "darwin")), "wait4 supported platforms")
    def test_process_timing_rss_and_timeout(self):
        ms, rss, out = bench.measured([sys.executable, "-c", "print(123)"], "123\n")
        self.assertGreater(ms, 0)
        self.assertGreater(rss, 0)
        self.assertEqual(out, "123\n")
        with self.assertRaises(RuntimeError):
            bench.measured([sys.executable, "-c", "print(123)"], "124\n")
        with self.assertRaises(TimeoutError):
            bench.measured([sys.executable, "-c", "import time; time.sleep(3)"], timeout=.2)

    @unittest.skipUnless(shutil.which("c++") and sys.platform.startswith(("linux", "darwin")),
                         "native wait4 launcher required")
    def test_native_measurement(self):
        with tempfile.TemporaryDirectory() as tmp:
            helper = Path(tmp) / "measure"
            subprocess.run(["c++", "-std=c++17", "-O2", ROOT/"benchmarks/rc5_measure.cpp",
                            "-o", helper], check=True)
            previous = bench.MEASURE
            bench.MEASURE = helper
            try:
                ms, rss, out = bench.measured([sys.executable, "-c", "print(123)"], "123\n")
                self.assertGreater(ms, 0)
                self.assertGreater(rss, 0)
                self.assertEqual(out, "123\n")
                with self.assertRaises(TimeoutError):
                    bench.measured([sys.executable, "-c", "import time; time.sleep(3)"], timeout=.2)
            finally:
                bench.MEASURE = previous

    @unittest.skipUnless(shutil.which("c++"), "native C++ compiler required")
    def test_actual_native_wire_matches_python(self):
        fixtures = [[], [0], [-128, 127, 1], [-32768, 32767, -129, 128],
                    [-(1<<31), (1<<31)-1, -32769, 32768],
                    [-(1<<63), (1<<63)-1, -(1<<31)-1, 1<<31]]
        literals = ["{" + ",".join("-9223372036854775807LL-1" if x == -(1<<63) else f"{x}LL" for x in xs) + "}"
                    for xs in fixtures]
        src = '#include "data.hpp"\n#include <iostream>\nint main(){\n'
        src += 'for(auto xs: std::vector<std::vector<vd::I>>{' + ",".join(literals) + '}) {\n'
        src += 'auto p=vd::pack(xs); auto b=vd::serialize(p); if(b.owner!=p.payload.owner) return 2;\n'
        src += 'auto q=vd::deserialize(b); if(q.payload.owner!=b.owner || vd::unpack(q)!=xs)return 3;\n'
        src += 'std::cout<<vd::toHex(b)<<"\\n";}}'
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            source = path/"wire.cpp"
            source.write_text(src)
            binary = path/"wire"
            subprocess.run(["c++", "-std=c++17", "-O2", "-I", ROOT/"runtime",
                            source, "-lz", "-o", binary], check=True)
            actual = subprocess.check_output([binary], text=True).splitlines()
            self.assertEqual(actual, [PackedInts.from_values(xs).to_wire().hex() for xs in fixtures])


if __name__ == "__main__":
    unittest.main()
