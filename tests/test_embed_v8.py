"""Vanta native embedding ABI tests. Requires make embed."""
from concurrent.futures import ThreadPoolExecutor
import ctypes as C
from pathlib import Path
import sys
import unittest

from vanta import embed
from vanta.embed import EmbedError, Limits, Program

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "runtime/build" / ("libvanta_embed.dylib" if sys.platform == "darwin" else "libvanta_embed.so")
SOURCE = (ROOT / "examples/embedding.vanta").read_text(encoding="utf-8") + """
fn half(x: Float) -> Float { return x / 2.0; }
fn quiet() { }
fn invisible() -> Bytes { return bytesFromHex("dead"); }
fn risky(x: Int) -> Int { print("not released"); return x+1; }
fn repeat(n: Int) -> Int {
    var i=0;
    while i < n { i=i+1; }
    return i;
}
"""

@unittest.skipUnless(LIB.is_file(), "build native embedding library with make embed")
class NativeEmbedding(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bytecode = __import__("vanta.bytecode", fromlist=["compile_source"]).compile_source(SOURCE).encode("utf-8")

    def new(self):
        return Program(self.bytecode, library=LIB)

    def test_cooperative_deadline_and_reuse(self):
        with self.new() as p:
            with self.assertRaises(EmbedError) as error:
                p.invoke("repeat", 90_000_000, limits=Limits(steps=100_000_000), timeout_ms=1)
            self.assertEqual(error.exception.code, 7)
            self.assertEqual(p.invoke("add", 2, 3, timeout_ms=1000).value, 5)
            for bad in (0, 30001, True, 1.5):
                with self.assertRaises(ValueError):
                    p.invoke("add", 1, 2, timeout_ms=bad)

    def test_typed_scalars_stdout_and_lifetime(self):
        with self.new() as p:
            self.assertEqual(p.invoke("add", 20, 22).value, 42)
            self.assertIs(p.invoke("qualifies", 725, 8000).value, True)
            self.assertIs(p.invoke("qualifies", 650, 8000).value, False)
            self.assertEqual(p.invoke("half", 1.0).value, 0.5)
            self.assertIsNone(p.invoke("quiet").value)
            self.assertEqual(p.invoke("main").stdout, "Select a function from the host\n")
            value = p.invoke("echo", "Résumé\0雪😀")
            self.assertEqual(value.value, "Résumé\0雪😀")
            self.assertEqual(value.stdout, "Résumé\0雪😀\n")
            self.assertEqual(p.invoke("echo", "").value, "")
        self.assertEqual(value.value, "Résumé\0雪😀")
        p.close()
        with self.assertRaisesRegex(RuntimeError, "closed"):
            p.invoke("main")

    def test_function_type_and_capability_rejection(self):
        with self.new() as p:
            for name, args, code in [
                ("add", (1,), 1), ("add", (True, 1), 1), ("add", (1.0, 1), 1),
                ("echo", (5,), 1), ("missing", (), 1), ("bytesFromHex", ("ff",), 1),
                ("invisible", (), 4), ("../foo", (), 1), ("a\0b", (), 1),
            ]:
                with self.subTest(name=name, args=args):
                    with self.assertRaises(EmbedError) as e:
                        p.invoke(name, *args)
                    self.assertEqual(e.exception.code, code)
            for value in [2**63, -(2**63)-1, float("inf"), float("nan")]:
                with self.assertRaises(ValueError):
                    p.invoke("add", value, 1)
            with self.assertRaises(TypeError):
                p.invoke("echo", ["not scalar"])
            with self.assertRaises(ValueError):
                p.invoke("echo", "é" * 101, limits=Limits(string_bytes=200))

    def test_bounds_and_sanitized_errors(self):
        with self.new() as p:
            for name, args, limits in [
                ("repeat", (10000,), Limits(steps=20)),
                ("echo", ("123456",), Limits(output_bytes=4)),
                ("echo", ("123456",), Limits(output_bytes=7)),  # printed bytes fit, returned bytes do not
                ("risky", (2**63-1,), Limits()),
                ("add", (1, 2), Limits(allocation_bytes=1)),
            ]:
                with self.subTest(name=name):
                    with self.assertRaises(EmbedError) as e:
                        p.invoke(name, *args, limits=limits)
                    self.assertEqual(e.exception.code, 3)
                    self.assertEqual(str(e.exception), "execution rejected by native VM")
            with self.assertRaises(ValueError):
                p.invoke("main", limits=Limits(steps=2**64))
            self.assertEqual(p.invoke("add", 2, 3).value, 5)

    def test_independent_verifier(self):
        for malformed in [b"not bytecode", self.bytecode + b"trailing\n", b"VANTA-BC 2\nDONE\n"]:
            with self.assertRaises(EmbedError) as e:
                Program(malformed, library=LIB)
            self.assertEqual(e.exception.code, 2)
        with self.assertRaises(ValueError):
            Program(b"x" * (4 * 1024 * 1024 + 1), library=LIB)

    def test_nominal_erasure_internal_entrypoint_is_not_callable(self):
        source = '''
        enum State { Good, Bad }
        fn accepts(state: State) -> Bool { return state == State.Good; }
        fn wrapper(flag: Bool) -> Bool {
            if flag { return accepts(State.Good); }
            return accepts(State.Bad);
        }
        fn main() {}
        '''
        from vanta.bytecode import compile_source
        artifact = compile_source(source).encode("utf-8")
        self.assertIn(b"FUNC __v8_internal_accepts", artifact)
        with Program(artifact, library=LIB) as p:
            self.assertIs(p.invoke("wrapper", True).value, True)
            self.assertIs(p.invoke("wrapper", False).value, False)
            for name, args in [("accepts", (0,)), ("__v8_internal_accepts", (99,))]:
                with self.assertRaises(EmbedError) as e:
                    p.invoke(name, *args)
                self.assertEqual(e.exception.code, 1)

    def test_many_reused_invocations(self):
        with self.new() as p:
            with ThreadPoolExecutor(max_workers=4) as workers:
                outputs = tuple(workers.map(lambda i: p.invoke("add", i, 1).value, range(24)))
            self.assertEqual(outputs, tuple(range(1, 25)))

    def test_prepared_owns_source_and_concurrent_direct_calls(self):
        """Exercise shared native handle concurrently, not the Python wrapper lock."""
        lib=embed._load_library(LIB)
        raw=C.create_string_buffer(self.bytecode)
        p=C.c_void_p()
        self.assertEqual(lib.vanta_program_load(raw,len(self.bytecode),C.byref(p)),0)
        C.memset(raw,0,len(self.bytecode))
        def call(i):
            args=(embed._Value*2)()
            args[0].type=args[1].type=1
            args[0].integer=i;args[1].integer=21
            out=C.c_void_p()
            if lib.vanta_program_invoke(p,b"add",3,args,2,None,C.byref(out))!=0:
                raise AssertionError("concurrent invoke rejected")
            try:
                value=embed._Value()
                if lib.vanta_result_value(out,C.byref(value))!=0:
                    raise AssertionError("concurrent result rejected")
                return value.integer
            finally:
                lib.vanta_result_destroy(out)
        try:
            with ThreadPoolExecutor(max_workers=8) as workers:
                self.assertEqual(tuple(workers.map(call,range(128))),tuple(i+21 for i in range(128)))
        finally:
            lib.vanta_program_destroy(p)

    def test_direct_abi_invalid_utf8_no_partial_result(self):
        """Bypass Python validation to exercise exported C ABI."""
        lib = embed._load_library(LIB)
        self.assertEqual(lib.vanta_abi_version(), 1)
        raw = C.create_string_buffer(self.bytecode)
        p = C.c_void_p()
        self.assertEqual(lib.vanta_program_load(raw, len(self.bytecode), C.byref(p)), 0)
        try:
            out = C.c_void_p(123)
            data = C.create_string_buffer(b"\xc0\xaf")  # overlong invalid UTF-8
            values = (embed._Value * 1)()
            values[0].type = 4
            values[0].text = C.addressof(data)
            values[0].text_len = 2
            status = lib.vanta_program_invoke(p, b"echo", 4, values, 1, None, C.byref(out))
            self.assertEqual(status, 3)
            self.assertIsNone(out.value)

            out = C.c_void_p(123)
            values[0].type = 1
            values[0].text = None
            values[0].text_len = 0
            values[0].integer = 2**63 - 1
            status = lib.vanta_program_invoke(p, b"risky", 5, values, 1, None, C.byref(out))
            self.assertEqual(status, 3)
            self.assertIsNone(out.value)

            out = C.c_void_p(123)
            limits = Limits()._native()
            limits.abi_version = 255
            status = lib.vanta_program_invoke(p, b"main", 4, None, 0, C.byref(limits), C.byref(out))
            self.assertEqual(status, 1)
            self.assertIsNone(out.value)
        finally:
            lib.vanta_program_destroy(p)
        lib.vanta_program_destroy(None)
        lib.vanta_result_destroy(None)

if __name__ == "__main__":
    unittest.main()
