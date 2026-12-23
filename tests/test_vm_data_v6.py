"""V0.6 differential compact-data native tests and hostile bytecode inputs."""
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from vanta.__main__ import native_library
from vanta.bytecode import compile_source, native_signatures
from vanta.data import PackedInts, gzip_compress
from vanta.lang import run, VantaError

ROOT = Path(__file__).resolve().parents[1]
VM = Path(os.environ.get("VANTA_VM_TEST", str(ROOT/"runtime"/"build"/"vvm")))
def invoke(text, mode="run", *opts):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory)/"p.vbc"
        path.write_text(text, encoding="utf8")
        return subprocess.run([str(VM), mode, str(path), *opts],
                              capture_output=True, text=True, timeout=8)
def artifact(body, others=""):
    return "VANTA-BC 2\n"+others+"FUNC main 0 0 Unit\n"+body+"\nEND\nDONE\n"
def s(value):
    return "PUSHS " + (value.encode("utf8").hex() or "-")

class CompactCompilerV6(unittest.TestCase):
    def test_extended_signature_registry(self):
        native = native_signatures(compact=True)
        reference = native_library()
        for name,spec in native.items():
            self.assertIn(name,reference)
            self.assertEqual(spec.params, reference[name].params)
            self.assertEqual(spec.result, reference[name].result)
        self.assertIn("packPages",native)
        self.assertIn("packedSumSquares",native)
        self.assertIn("gzipCompress",native)
        self.assertNotIn("packPages",native_signatures())

    def test_opaque_guards_at_source(self):
        for src in (
            'fn main(){print(bytesFromHex("aa"));}',
            'fn main(){print(packInts([1]));}',
            'fn main(){print([bytesFromHex("aa")]);}',
            'fn main(){print(bytesFromHex("aa")==bytesFromHex("bb"));}',
            'fn main(){print(pagedAt(packInts([1]),0));}',
            'fn main(){let n=packedAt(packInts([1]),true);}',
        ):
            with self.subTest(src=src),self.assertRaises(VantaError):
                compile_source(src)

@unittest.skipUnless(VM.is_file() and os.access(VM,os.X_OK), "build VVM first")
class CompactVMV6(unittest.TestCase):
    def differential(self,src):
        out=io.StringIO();run(src,natives=native_library(),output=out)
        text=compile_source(src)
        self.assertEqual(text,compile_source(src))
        result=invoke(text)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout,out.getvalue())

    def rejected(self,src,msg="",*opts):
        result=invoke(compile_source(src),"run",*opts)
        self.assertNotEqual(result.returncode,0,result.stdout)
        if msg:self.assertIn(msg,result.stderr)
        self.assertNotIn("Traceback",result.stderr)
        return result

    def test_bytes_codecs_and_function_boundary(self):
        self.differential('''
        fn pass(x:Bytes)->Bytes{return x;}
        fn main(){
          let x=pass(bytesFromHex("00ff805a"));
          print(byteLength(x));print(byteAt(x,1));print(bytesToHex(x));
          print(bytesToHex(asciiEncode("ASCII")));
          print(asciiDecode(asciiEncode("ASCII")));
          let french=latin1Encode("Café"); print(latin1Decode(french));print(bytesToHex(french));
          print(utf8Decode(utf8Encode("你好😀")));
          print(bytesToHex(bytesFromHex("")));
          let a:List[Bytes]=[x]; print(byteAt(a[0],2));
        }''')

    def test_widths_and_exact_reductions(self):
        self.differential('''
          fn pass(x:PackedInts)->PackedInts{return x;}
          fn main(){
            let a=packInts([-128,127,0]);let b=packInts([-32768,32767]);
            let c=packInts([2147483647]);let d=packInts([-9223372036854775807,9223372036854775807]);
            print(packedWidth(a)); print(packedWidth(b));print(packedWidth(c));print(packedWidth(d));
            print(packedSum(a));print(packedSum(b));print(packedSumSquares(b));print(packedSum(d));
            let restored=pass(packedDeserialize(packedSerialize(d)));
            print(packedAt(restored,0));print(packedToList(restored));
            let empty:List[Int]=[];let p=packInts(empty);
            print(packedCount(p));print(packedSum(p));print(packedToList(p));
          }
        ''')

    def test_compression_and_wire_and_pages(self):
        vals=([1,-2,3,0])*2500
        wire=PackedInts.from_values(vals).to_wire()
        self.differential(f'''
          fn pass(x:PagedPacked)->PagedPacked{{return x;}}
          fn main(){{
            let wire=bytesFromHex("{wire.hex()}");
            let restored=gzipDecompress(gzipCompress(wire,3),byteLength(wire));
            let p=packedDeserialize(restored);print(packedCount(p));print(packedSum(p));
            let pages=pass(packPages(p,4096,4096,3));
            print(pagedCount(pages)); print(pagedAt(pages,4095));print(pagedAt(pages,4096));
            print(pagedAt(pages,9999));print(pagedAt(pages,1));
            let cold=packPages(p,4096,0,0);print(pagedAt(cold,1234));
          }}
        ''')

    def test_invalid_inputs_and_overflow(self):
        valid=PackedInts.from_values([1,2,3]).to_wire()
        bad=valid[:-1]+bytes([valid[-1]^1])
        z=gzip_compress(b"0123456789",level=3)
        srcs=[
          ('let b=bytesFromHex("a");',"invalid hex"),
          ('let b=bytesFromHex("gg");',"hexadecimal"),
          ('let x=asciiDecode(bytesFromHex("ff"));',"invalid ASCII"),
          ('let x=utf8Decode(bytesFromHex("c080"));',"UTF-8"),
          ('let x=asciiEncode("é");',"representable"),
          ('let x=byteAt(bytesFromHex("aa"),-1);',"index"),
          ('let x=packedAt(packInts([1]),1);',"index"),
          ('let x=packedSum(packInts([9223372036854775807,1]));',"overflow"),
          ('let x=packedSumSquares(packInts([3037000500]));',"overflow"),
          (f'let p=packedDeserialize(bytesFromHex("{bad.hex()}"));',"CRC"),
          (f'let b=gzipDecompress(bytesFromHex("{z.hex()}"),9);',"decompression limit"),
          (f'let b=gzipDecompress(bytesFromHex("{(z+b"junk").hex()}"),10);',"trailing"),
          (f'let b=gzipDecompress(bytesFromHex("{z[:-1].hex()}"),10);',"truncated"),
          ('let b=gzipCompress(bytesFromHex("aa"),10);',"level"),
          ('let p=packPages(packInts([1]),2,0,3);',"page size"),
          ('let p=packPages(packInts([1]),4096,-1,3);',"cache"),
          ('let p=pagedAt(packPages(packInts([1]),4096,0,3),-1);',"index"),
        ]
        for expr,msg in srcs:
            with self.subTest(expr=expr):
                self.rejected("fn main(){"+expr+"}",msg)

    def test_native_preflight_resource_budget(self):
        z=gzip_compress(b"a"*100,level=1)
        source=f'fn main(){{let b=gzipDecompress(bytesFromHex("{z.hex()}"),8000000);print(byteLength(b));}}'
        self.rejected(source,"allocation budget","--allocation-mib","1","--max-steps","100000000")
        self.rejected(source,"step budget","--max-steps","200")
        self.rejected('fn main(){let p=packPages(packInts([1,2]),4096,0,3);while true{let n=pagedAt(p,0);}}',
                      "allocation budget","--allocation-mib","1","--max-steps","100000000")

    def test_hostile_bytes_and_packed_ops(self):
        setup=s("aa")+"\nCALL bytesFromHex 1"
        for body in (
          setup+"\nPRINT\nRET",
          setup+"\nLIST 1\nPRINT\nRET",
          setup+"\nDUP\nEQ\nPOP\nPUSHU\nRET",
          setup+"\nLEN\nPOP\nPUSHU\nRET",
          setup+"\nCALL packedCount 1\nPOP\nPUSHU\nRET",
          s("aa")+"\nCALL byteLength 1\nPOP\nPUSHU\nRET",
          "PUSHI 0\nPUSHI 0\nCALL packedAt 2\nPOP\nPUSHU\nRET",
          "PUSHI 1\nLIST 1\nCALL packInts 1\nPRINT\nRET",
        ):
            with self.subTest(body=body):
                result=invoke(artifact(body))
                self.assertNotEqual(result.returncode,0,result.stdout)
                self.assertEqual(result.stdout,"")

    def test_verifier_native_arity_and_type_and_legacy_name_collision(self):
        for body in ("PUSHI 1\nCALL bytesFromHex 2\nPOP\nPUSHU\nRET",
                     "PUSHU\nCALL unknownNative 1\nPOP\nPUSHU\nRET"):
            self.assertNotEqual(invoke(artifact(body),"verify").returncode,0)
        unknown="FUNC f 1 1 FakeType Bytes\nLOAD 0\nRET\nEND\n"
        self.assertNotEqual(invoke(artifact("PUSHU\nRET",unknown),"verify").returncode,0)
        # V0.2 allowed user-defined function names later added to the compact
        # registry. Existing VBC 2 artifacts must retain that meaning.
        legacy="FUNC bytesFromHex 0 0 Int\nPUSHI 7\nRET\nEND\n"
        result=invoke(artifact("CALL bytesFromHex 0\nPRINT\nRET",legacy))
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout,"7\n")
