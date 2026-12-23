import io, shutil, subprocess, tempfile, unittest
from pathlib import Path
from vanta.data import PackedInts, packed_sum, packed_sum_squares, DataError
from vanta.aot import build_native
from vanta.lang import run
from vanta.__main__ import native_library

CXX=shutil.which("g++") or shutil.which("c++")
class PackedReductions(unittest.TestCase):
    def test_checked_and_widths(self):
        for xs in [[],[-128,0,127],[-32768,128],[-2147483648,3],[1<<31,-(1<<31)]]:
            p=PackedInts.from_values(xs)
            self.assertEqual(packed_sum(p),sum(xs))
            if sum(x*x for x in xs)<1<<63:self.assertEqual(packed_sum_squares(p),sum(x*x for x in xs))
            else:
                with self.assertRaises(DataError):packed_sum_squares(p)
        for xs in [[(1<<63)-1,1,-1],[-(1<<63),-1,1]]:
            with self.assertRaises(DataError):packed_sum(PackedInts.from_values(xs))

@unittest.skipUnless(CXX,"native compiler unavailable")
class V05AOT(unittest.TestCase):
    def compare(self,source):
        out=io.StringIO();run(source,natives=native_library(),output=out)
        with tempfile.TemporaryDirectory() as d:
            exe=build_native(source,Path(d)/"test")
            r=subprocess.run([str(exe)],capture_output=True,text=True,timeout=10)
            self.assertEqual(r.returncode,0,r.stderr)
            self.assertEqual(r.stdout,out.getvalue())
    def test_alias_snapshot_sort_and_top(self):
        self.compare("""
          fn unchanged(xs:List[Int])->List[Int] { return xs; }
          fn main() {
            var a=[3,1,2]; let snapshot=a;
            let sorted=sortInts(a); let largest=topInts(a,2);
            let empty=topInts(a,0);
            a=[4,5,6];
            print(snapshot); print(sorted); print(largest); print(empty);
            print(unchanged(snapshot)); print(snapshot==sorted);
            print(snapshot==unchanged(snapshot));
            var b=[1,2,3];
            for x in b { print(x); b=[10,11]; }
            print(b); print(a);
          }
        """)
    def test_packed_reductions_source_and_native(self):
        self.compare((Path(__file__).resolve().parents[1]/"examples/compact_compute.vanta").read_text())
        self.compare("fn main(){let p=packInts([-2147483648,3]); print(packedSum(p)); print(packedSumSquares(p));}")
    def test_paged_source_and_native(self):
        self.compare("""fn main(){
            let p = packInts([-128,127,0,3]);
            let pages = packPages(p,4096,4096,3);
            print(pagedCount(pages)); print(pagedAt(pages,0)); print(pagedAt(pages,3));
        }""")
    def test_overflow_native(self):
        with tempfile.TemporaryDirectory() as d:
            for body in ["packedSum(packInts([9223372036854775807,1,-1]))","packedSumSquares(packInts([3037000500]))"]:
                exe=build_native("fn main(){print("+body+");}",Path(d)/"test")
                r=subprocess.run([str(exe)],capture_output=True,text=True,timeout=10)
                self.assertNotEqual(r.returncode,0)
                self.assertIn("overflow",r.stderr)
