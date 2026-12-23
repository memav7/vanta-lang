import io, importlib.util, shutil, subprocess, tempfile, unittest
from pathlib import Path
from vanta.aot import build_native, emit_cpp
from vanta.lang import run, VantaError
from vanta.__main__ import native_library
from vanta.data import PackedInts, packed_sum_where, zstd_compress, zstd_decompress, DataError
CXX=shutil.which("g++") or shutil.which("c++")
ZSTD=importlib.util.find_spec("zstandard") is not None

class CompactTests(unittest.TestCase):
    def test_filtered_sum(self):
        k=PackedInts.from_values([1,0,1,-1]);v=PackedInts.from_values([100,2,-3,10])
        self.assertEqual(packed_sum_where(k,v,1,1),97)
        self.assertEqual(packed_sum_where(k,v,2,9),0)
        for a,b,l,h in [(k,v,2,1),(k,PackedInts.from_values([]),0,1),(PackedInts.from_values([1,1]),PackedInts.from_values([(1<<63)-1,1]),1,1)]:
            with self.assertRaises(DataError):packed_sum_where(a,b,l,h)
    @unittest.skipUnless(ZSTD,"optional zstandard missing")
    def test_zstd_limits(self):
        for data in [b"", b'abc\x00\xff'*1000, bytes(range(256))]:
            c=zstd_compress(data)
            self.assertEqual(zstd_decompress(c,max_output=len(data)),data)
            for bad in [c[:-1],c+b'!',c+c,bytes([c[0]^1])+c[1:]]:
                with self.assertRaises(DataError):zstd_decompress(bad,max_output=len(data))
            if data:
                with self.assertRaises(DataError):zstd_decompress(c,max_output=len(data)-1)
        with self.assertRaises(DataError):zstd_compress(b'hi',level=0)
        import zstandard as z
        unknown=z.ZstdCompressor(write_content_size=False).compress(b'abcdef')
        with self.assertRaises(DataError):zstd_decompress(unknown,max_output=100)

@unittest.skipUnless(CXX,"native compiler unavailable")
class AOTOptimizations(unittest.TestCase):
    def execute(self,source,args=()):
        with tempfile.TemporaryDirectory() as d:
            exe=build_native(source,Path(d)/"app",cxx=CXX)
            return subprocess.run([str(exe),*map(str,args)],capture_output=True,text=True,timeout=10)
    def compare(self,source):
        expected=io.StringIO();run(source,natives=native_library(),output=expected)
        result=self.execute(source)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout,expected.getvalue())
    def test_borrow_and_snapshot(self):
        s='''fn identity(xs:List[Int])->List[Int] { let alias=xs; return alias; }
        fn text(s:String)->String { let alias=s;return alias; }
        fn main(){
          var a=[3,1,2];let before=a;let shared=before;a=[9];
          print(identity(shared));print(before);print(a);
          var s="abcdefghijklmnopqrstuvwxyz0123456789";
          let original=s;s="Café";print(text(original));print(s);print(len(s));print(s>"Ca");
          print(bytesToHex(utf8Encode(s)));
          var y=[4,5,6];for i in y {print(i);y=[7];}print(y);
        }'''
        c=emit_cpp(s)
        self.assertIn('const va::L&',c);self.assertIn('const va::Text&',c)
        self.compare(s)
    def test_reduction_loops(self):
        s='''fn main() {
          let xs=[-3,2,1];var sum=-7;var squares=-10;
          for x in xs {sum=sum+x;}
          for x in xs {squares=squares+x*x;}
          print(sum);print(squares);
          let empty:List[Int]=[];for x in empty { squares=squares+x*x; }print(squares);
          var a=0;for x in xs {a=a+x; print(x);}print(a);
        }'''
        c=emit_cpp(s);self.assertIn('va::reduceSum(',c);self.assertIn('va::reduceSquares(',c)
        self.compare(s)
    def test_reduction_checked_overflow(self):
        for expr,initial in [('x','9223372036854775807'),('x*x','0'),('x*x','9223372036854775807')]:
            value=3037000500 if initial=='0' else 1
            source=f'fn main(){{var s={initial};for x in [{value}]{{s=s+{expr};}}print(s);}}'
            result=self.execute(source);self.assertNotEqual(result.returncode,0);self.assertIn('overflow',result.stderr)
        # Negative initial value can legitimately make a sum of squares fit.
        self.compare('fn main(){var s=-9223372036854775807;for x in [3037000499,3037000499]{s=s+x*x;}print(s);}')
    def test_columnar(self):
        self.compare('fn main(){let k=packInts([1,0,1,2]);let v=packInts([10,2,-3,17]); print(packedSumWhere(k,v,1,1));}')
    @unittest.skipUnless(ZSTD,"optional Python zstandard missing")
    def test_zstd_source_and_native(self):
        # Native build also needs Zstandard development headers/library.
        s='fn main(){let raw=bytesFromHex("ff01020300");let zipped=zstdCompress(raw,3); print(bytesToHex(zstdDecompress(zipped,5)));print(byteLength(zstdDecompress(zstdCompress(bytesFromHex(""),1),0)));}'
        self.compare(s)
        wire=zstd_compress(b'hello')
        self.assertEqual(self.execute(f'fn main(){{print(asciiDecode(zstdDecompress(bytesFromHex("{wire.hex()}"),5)));}}').stdout,'hello\n')
        # Source and AOT should both reject trailing bytes.
        bad=(wire+b'!').hex()
        self.assertNotEqual(self.execute(f'fn main(){{print(byteLength(zstdDecompress(bytesFromHex("{bad}"),10)));}}').returncode,0)
