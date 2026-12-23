import gzip, io, random, shutil, subprocess, tempfile, unittest
from pathlib import Path
from vanta.data import PackedInts, encode_text, decode_text, gzip_compress, gzip_decompress, DataError
from vanta.aot import build_native,emit_cpp
from vanta.lang import VantaError

class DataTests(unittest.TestCase):
    def test_non_unicode_and_explicit_encodings(self):
        self.assertEqual(encode_text("Café","latin1"),b"Caf\xe9")
        self.assertEqual(encode_text("Café","utf8"),b"Caf\xc3\xa9")
        self.assertEqual(decode_text(b"\x80","windows1252"),"€")
        self.assertEqual(decode_text(b"\xff\x00","latin1"),"ÿ\x00")
        for f,args in [(encode_text,("é","ascii")),(decode_text,(b"\xff","utf8")),
                       (decode_text,(b"\xff","ascii")),(encode_text,("€","latin1"))]:
            with self.assertRaises(DataError):f(*args)

    def test_source_language_data_types(self):
        from vanta.lang import run,check,VantaError
        from vanta.__main__ import native_library
        out=io.StringIO();run('fn main(){ let b=bytesFromHex("ff0001"); print(byteAt(b,0)); print(bytesToHex(gzipDecompress(gzipCompress(b,3),10))); }',natives=native_library(),output=out)
        self.assertEqual(out.getvalue(),"255\nff0001\n")
        with self.assertRaises(VantaError):check('fn main(){print(bytesFromHex("ff"));}',native_library())
    def test_signed_width_boundaries(self):
        for xs,w in [([],1),([-128,127,0],1),([-129,128],2),([-32768,32767],2),
                     ([-32769,32768],4),([-(1<<31),(1<<31)-1],4),([-(1<<63),(1<<63)-1],8)]:
            p=PackedInts.from_values(xs);self.assertEqual(p.width,w)
            self.assertEqual(len(p.payload),len(xs)*w)
            self.assertEqual(p.materialize(),xs)
            self.assertEqual(PackedInts.from_wire(p.to_wire()).materialize(),xs)
            self.assertEqual(p.to_array().tolist(),xs)
        with self.assertRaises(DataError):PackedInts.from_values([True])
        with self.assertRaises(DataError):PackedInts.from_values([1<<63])

    def test_zero_copy_wire_and_corruption(self):
        p=PackedInts.from_values(range(-100,100));wire=p.to_wire()
        result=PackedInts.from_wire(wire)
        self.assertIs(result.to_wire(),wire)
        self.assertIs(result.payload.obj,wire)
        self.assertTrue(result.payload.readonly)
        self.assertEqual(result[-1],99)
        for bad in [wire[:-1],wire+b"!",bytes([0])+wire[1:],wire[:4]+bytes([3])+wire[5:],
                    wire[:-1]+bytes([wire[-1]^1]),wire[:8]+b"\xff\xff\xff\xff"+wire[12:]]:
            with self.assertRaises(DataError):PackedInts.from_wire(bad)
        with self.assertRaises(DataError):PackedInts.from_wire(wire,max_count=1)
        with self.assertRaises(DataError):PackedInts.from_wire(bytearray(wire))

    def test_gzip_interop_limits_and_trailing(self):
        b=b"\x00\xffABC"*10000
        g=gzip_compress(b,level=3)
        self.assertEqual(gzip.decompress(g),b)
        self.assertEqual(gzip_decompress(gzip.compress(b),max_output=len(b)),b)
        self.assertEqual(gzip_decompress(g,max_output=len(b)),b)
        with self.assertRaises(DataError):gzip_decompress(g,max_output=len(b)-1)
        for bad in [g[:-1],g+b"x",g+g,g[:-5]+bytes([g[-5]^1])+g[-4:]]:
            with self.assertRaises(DataError):gzip_decompress(bad,max_output=2*len(b))
        self.assertEqual(gzip_decompress(gzip_compress(b""),max_output=0),b"")

CXX=shutil.which("g++") or shutil.which("c++")
@unittest.skipUnless(CXX,"native compiler unavailable")
class NativeDataTests(unittest.TestCase):
    def invoke(self,source):
        with tempfile.TemporaryDirectory() as d:
            dest=build_native(source,Path(d)/"p")
            return subprocess.run([str(dest)],capture_output=True,text=True,timeout=10)
    def test_wire_exact_interop_and_gzip(self):
        r=self.invoke('''fn main(){
            let p=packInts([-128,127,-1,0]);
            let wire=packedSerialize(p);
            print(bytesToHex(wire));
            print(bytesToHex(gzipCompress(wire,3)));
            let x=packedDeserialize(gzipDecompress(gzipCompress(wire,3),2048));
            print(packedAt(x,0));
        }''')
        self.assertEqual(r.returncode,0,r.stderr)
        lines=r.stdout.splitlines();wire=PackedInts.from_values([-128,127,-1,0]).to_wire()
        self.assertEqual(bytes.fromhex(lines[0]),wire)
        self.assertEqual(gzip_decompress(bytes.fromhex(lines[1]),max_output=2048),wire)
        self.assertEqual(lines[2],"-128")
    def test_python_frame_and_all_signed_widths_native(self):
        values=[-(1<<63),-32769,-1,0,32768,(1<<63)-1]
        wire=PackedInts.from_values(values).to_wire()
        compressed=gzip_compress(wire)
        source='fn main() { let p=packedDeserialize(gzipDecompress(bytesFromHex("'+compressed.hex()+'"),10000)); print(packedWidth(p));'
        source+=''.join(f"print(packedAt(p,{i}));" for i in range(len(values)))+" print(packedToList(p)); }"
        r=self.invoke(source)
        self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(r.stdout.splitlines(),["8",*map(str,values),str(values)])
    def test_native_rejects_invalid_bytes_and_expansion(self):
        wire=PackedInts.from_values([1,2,3]).to_wire()
        bad=wire[:-1]+bytes([wire[-1]^1])
        for source in [
            'fn main(){print(utf8Decode(bytesFromHex("ff")));}',
            'fn main(){print(asciiDecode(bytesFromHex("80")));}',
            'fn main(){let b=gzipCompress(bytesFromHex("01020304"),3);print(byteLength(gzipDecompress(b,3)));}',
            'fn main(){let p=packedDeserialize(bytesFromHex("'+bad.hex()+'"));print(packedCount(p));}',
            'fn main(){let b=gzipDecompress(bytesFromHex("'+(gzip_compress(b"abc")+b"trailing").hex()+'"),100);print(byteLength(b));}'
        ]:
            self.assertNotEqual(self.invoke(source).returncode,0)
        with self.assertRaises(VantaError):emit_cpp('fn main(){print(bytesFromHex("ff"));}')

class PageTests(unittest.TestCase):
    def test_adaptive_pages_and_bounded_cache(self):
        from vanta.data import PagedPacked
        values=[i%50-25 for i in range(30000)]
        packed=PackedInts.from_values(values)
        pages=PagedPacked(packed,page_bytes=4096,cache_bytes=4096)
        self.assertLess(pages.stored_payload_bytes,pages.raw_payload_bytes)
        self.assertGreater(pages.compressed_pages,0)
        for i in (0,4095,4096,9999,29999,-1):
            self.assertEqual(pages[i],values[i])
            self.assertLessEqual(pages.cached_payload_bytes,4096)
        self.assertEqual(list(pages),values)
        pages.clear_cache()
        self.assertEqual(pages.cached_payload_bytes,0)
    def test_incompressible_raw_fallback(self):
        from vanta.data import PagedPacked
        rng=random.Random(183)
        xs=[rng.randrange(-32768,32768) for _ in range(10000)]
        pages=PagedPacked(PackedInts.from_values(xs),page_bytes=4096,cache_bytes=0)
        self.assertLessEqual(pages.stored_payload_bytes,pages.raw_payload_bytes)
        self.assertEqual(list(pages),xs)
