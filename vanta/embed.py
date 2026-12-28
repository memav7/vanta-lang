"""Native VVM embedding SDK (experimental ABI v1, scalar-only).

The host is responsible for selecting trustworthy compiled modules and
entrypoints, process isolation for untrusted guests, and wall-clock/RSS limits.
There is no ambient DB, filesystem, network, or Python callback capability.
Only the VM's built-in computation operations are exposed.
"""
from __future__ import annotations

import ctypes as C
from dataclasses import dataclass
from pathlib import Path
import sys
import threading

ABI_VERSION = 1
_MAX_ARTIFACT = 4 * 1024 * 1024
_MAX_SOURCE = 256 * 1024
_MAX_STRING = 1_000_000
_MAX_ARGS = 128
_UNIT, _INT, _FLOAT, _BOOL, _STRING = range(5)


class EmbedError(RuntimeError):
    """A sanitized native ABI diagnostic; code is the stable numeric status."""

    def __init__(self, code: int, message: str):
        self.code = code
        super().__init__(message)


class _Value(C.Structure):
    _fields_ = [
        ("type", C.c_uint32), ("reserved", C.c_uint32),
        ("integer", C.c_int64), ("number", C.c_double),
        ("text", C.c_void_p), ("text_len", C.c_size_t),
    ]


class _Limits(C.Structure):
    _fields_ = [
        ("struct_size", C.c_uint32), ("abi_version", C.c_uint32),
        ("steps", C.c_uint64), ("allocation_bytes", C.c_uint64),
        ("output_bytes", C.c_uint64), ("frame_depth", C.c_uint64),
        ("stack_items", C.c_uint64), ("list_items", C.c_uint64),
        ("string_bytes", C.c_uint64),
    ]


@dataclass(frozen=True, slots=True)
class Limits:
    steps: int = 1_000_000
    allocation_bytes: int = 64 * 1024 * 1024
    output_bytes: int = 1_000_000
    frame_depth: int = 128
    stack_items: int = 4096
    list_items: int = 100_000
    string_bytes: int = _MAX_STRING

    def _native(self) -> _Limits:
        values = (
            self.steps, self.allocation_bytes, self.output_bytes,
            self.frame_depth, self.stack_items, self.list_items, self.string_bytes,
        )
        caps = (100_000_000, 256 * 1024 * 1024, 1_000_000, 128, 4096, 100_000, _MAX_STRING)
        if any(type(value) is not int or not 1 <= value <= cap
               for value, cap in zip(values, caps)):
            raise ValueError("invalid embedding limits")
        return _Limits(C.sizeof(_Limits), ABI_VERSION, *values)


@dataclass(frozen=True, slots=True)
class Invocation:
    """Typed result and captured output (both copied into Python ownership)."""

    value: None | int | float | bool | str
    stdout: str


def _load_library(library=None):
    if library is None:
        filename = "libvanta_embed.dylib" if sys.platform == "darwin" else "libvanta_embed.so"
        path = Path(__file__).resolve().parents[1] / "runtime" / "build" / filename
    else:
        path = Path(library).expanduser().resolve()
    if not path.is_file():
        raise RuntimeError("native Vanta embedding library not found; run 'make embed'")
    lib = C.CDLL(str(path))
    lib.vanta_abi_version.argtypes = []
    lib.vanta_abi_version.restype = C.c_uint32
    if lib.vanta_abi_version() != ABI_VERSION:
        raise RuntimeError("incompatible native Vanta embedding ABI")
    lib.vanta_status_message.argtypes = [C.c_uint32]
    lib.vanta_status_message.restype = C.c_char_p
    lib.vanta_program_load.argtypes = [C.c_void_p, C.c_size_t, C.POINTER(C.c_void_p)]
    lib.vanta_program_load.restype = C.c_uint32
    if hasattr(lib, "vanta_program_load_register"):
        lib.vanta_program_load_register.argtypes = [
            C.c_void_p, C.c_size_t, C.c_char_p, C.c_size_t, C.POINTER(C.c_void_p)
        ]
        lib.vanta_program_load_register.restype = C.c_uint32
    lib.vanta_program_destroy.argtypes = [C.c_void_p]
    lib.vanta_program_destroy.restype = None
    lib.vanta_program_invoke.argtypes = [
        C.c_void_p, C.c_char_p, C.c_size_t, C.POINTER(_Value), C.c_size_t,
        C.POINTER(_Limits), C.POINTER(C.c_void_p),
    ]
    lib.vanta_program_invoke.restype = C.c_uint32
    if hasattr(lib, "vanta_program_invoke_timed"):
        lib.vanta_program_invoke_timed.argtypes = [
            *lib.vanta_program_invoke.argtypes[:-1], C.c_uint64, C.POINTER(C.c_void_p)
        ]
        lib.vanta_program_invoke_timed.restype = C.c_uint32
    lib.vanta_result_value.argtypes = [C.c_void_p, C.POINTER(_Value)]
    lib.vanta_result_value.restype = C.c_uint32
    lib.vanta_result_output.argtypes = [C.c_void_p, C.POINTER(C.c_void_p), C.POINTER(C.c_size_t)]
    lib.vanta_result_output.restype = C.c_uint32
    lib.vanta_result_destroy.argtypes = [C.c_void_p]
    lib.vanta_result_destroy.restype = None
    return lib


def _check(lib, status):
    if status:
        raise EmbedError(status, lib.vanta_status_message(status).decode("ascii"))


def _native_arg(value, max_string, keepalive):
    native = _Value()
    if value is None:
        native.type = _UNIT
    elif type(value) is bool:
        native.type = _BOOL
        native.integer = int(value)
    elif type(value) is int:
        if not -(2**63) <= value < 2**63:
            raise ValueError("integer outside signed 64-bit range")
        native.type = _INT
        native.integer = value
    elif type(value) is float:
        import math
        if not math.isfinite(value):
            raise ValueError("float must be finite")
        native.type = _FLOAT
        native.number = value
    elif type(value) is str:
        if len(value) > max_string:
            raise ValueError("host string byte limit exceeded")
        data = value.encode("utf-8")
        if len(data) > max_string:
            raise ValueError("host string byte limit exceeded")
        buffer = C.create_string_buffer(data)
        keepalive.append(buffer)
        native.type = _STRING
        native.text = C.addressof(buffer)
        native.text_len = len(data)
    else:
        raise TypeError("scalar host input required (None/int/float/bool/str)")
    return native


def _decode(value):
    if value.type == _UNIT:
        return None
    if value.type == _INT:
        return value.integer
    if value.type == _FLOAT:
        return value.number
    if value.type == _BOOL:
        return bool(value.integer)
    if value.type == _STRING:
        return C.string_at(value.text, value.text_len).decode("utf-8")
    raise RuntimeError("unexpected native result type")


class Program:
    """Reusable verified native program. Serialize close/invoke per instance."""

    def __init__(self, bytecode: bytes, *, library=None, engine="stack", entrypoint=None):
        self._lock = threading.RLock()
        self._handle = C.c_void_p()
        if type(bytecode) is not bytes or not 1 <= len(bytecode) <= _MAX_ARTIFACT:
            raise ValueError("bytecode must be bytes of size 1..4 MiB")
        self._lib = _load_library(library)
        raw = C.create_string_buffer(bytecode)
        if engine == "stack" and entrypoint is None:
            _check(self._lib, self._lib.vanta_program_load(raw, len(bytecode), C.byref(self._handle)))
        elif engine == "register":
            if type(entrypoint) is not str or not 1 <= len(entrypoint) <= 128 or not entrypoint.isascii():
                raise ValueError("register engine requires an ASCII entrypoint")
            load = getattr(self._lib, "vanta_program_load_register", None)
            if load is None:
                raise RuntimeError("native Vanta library lacks register engine; rebuild embed")
            name = entrypoint.encode("ascii")
            _check(self._lib, load(raw, len(bytecode), name, len(name), C.byref(self._handle)))
        else:
            raise ValueError("invalid engine or entrypoint (stack or explicit register entrypoint required)")

    @classmethod
    def compile(cls, source: str, *, library=None, engine="stack", entrypoint=None):
        """Compile source with the Python compiler, then independently verify natively."""
        if type(source) is not str or len(source) > _MAX_SOURCE or len(source.encode("utf-8")) > _MAX_SOURCE:
            raise ValueError("source exceeds 256 KiB or is not a string")
        from .bytecode import compile_source
        return cls(compile_source(source).encode("utf-8"), library=library,
                   engine=engine, entrypoint=entrypoint)

    def invoke(self, name: str, *args, limits: Limits | None = None, timeout_ms: int | None = None) -> Invocation:
        """Run an explicitly selected user-defined function; no partial output on failure."""
        if timeout_ms is not None and (type(timeout_ms) is not int or not 1 <= timeout_ms <= 30000):
            raise ValueError("timeout_ms must be an integer in 1..30000")
        if type(name) is not str or not 1 <= len(name) <= 128:
            raise ValueError("invalid entrypoint name")
        try:
            encoded_name = name.encode("ascii")
        except UnicodeEncodeError:
            raise ValueError("entrypoint name must be ASCII") from None
        if len(args) > _MAX_ARGS:
            raise ValueError("too many host arguments")
        native_limits = (Limits() if limits is None else limits)._native()
        keepalive = []
        converted = []
        total_text = 0
        for arg in args:
            value = _native_arg(arg, min(native_limits.string_bytes,
                                         native_limits.allocation_bytes - total_text,
                                         _MAX_ARTIFACT - total_text), keepalive)
            total_text += value.text_len
            converted.append(value)
        array = (_Value * len(args))(*converted) if args else None
        with self._lock:
            if not self._handle.value:
                raise RuntimeError("Vanta program is closed")
            lib = self._lib
            handle = C.c_void_p()
            call_args = (self._handle, encoded_name, len(encoded_name), array, len(args),
                         C.byref(native_limits))
            if timeout_ms is None:
                status = lib.vanta_program_invoke(*call_args, C.byref(handle))
            else:
                timed = getattr(lib, "vanta_program_invoke_timed", None)
                if timed is None:
                    raise RuntimeError("native Vanta library lacks timed invocation; rebuild embed")
                status = timed(*call_args, timeout_ms, C.byref(handle))
            _check(lib, status)
            try:
                value = _Value()
                out = C.c_void_p()
                length = C.c_size_t()
                _check(lib, lib.vanta_result_value(handle, C.byref(value)))
                _check(lib, lib.vanta_result_output(handle, C.byref(out), C.byref(length)))
                return Invocation(_decode(value), C.string_at(out, length.value).decode("utf-8"))
            finally:
                lib.vanta_result_destroy(handle)

    def close(self):
        with self._lock:
            if self._handle.value:
                self._lib.vanta_program_destroy(self._handle)
                self._handle = C.c_void_p()

    def __enter__(self):
        if not self._handle.value:
            raise RuntimeError("Vanta program is closed")
        return self

    def __exit__(self, *_):
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass
