"""Core scalar conversions shared by every Vanta engine.

These are part of the language, not host capabilities. They're implemented
identically by the source interpreter (here), the native VVM
(runtime/execute.cpp) and the AOT runtime (runtime/aot.hpp), with the shared
C++ arithmetic in runtime/numeric.hpp. Errors are fatal runtime faults with
fixed messages, matching the VVM's.

- intToString / floatToString / boolToString: the exact text `print` emits.
- intDiv: floor division, consistent with `%`, so that
  a == intDiv(a, b) * b + a % b. Division by zero and
  intDiv(-2**63, -1) are faults.
- truncateToInt / floorToInt / ceilToInt / roundToInt: Float to Int.
  roundToInt rounds half away from zero. A result outside the signed
  64-bit range is a fault.
"""
from __future__ import annotations

import math

from .record_native import CoreDomainError

INT_MIN = -(1 << 63)
INT_MAX = (1 << 63) - 1

SIGNATURES: dict[str, tuple[tuple[str, ...], str]] = {
    "intToString": (("Int",), "String"),
    "floatToString": (("Float",), "String"),
    "boolToString": (("Bool",), "String"),
    "intDiv": (("Int", "Int"), "Int"),
    "truncateToInt": (("Float",), "Int"),
    "floorToInt": (("Float",), "Int"),
    "ceilToInt": (("Float",), "Int"),
    "roundToInt": (("Float",), "Int"),
}
NAMES = frozenset(SIGNATURES)


def int_div(a: int, b: int) -> int:
    if b == 0:
        raise CoreDomainError("division by zero")
    if a == INT_MIN and b == -1:
        raise CoreDomainError("integer overflow")
    return a // b


def _checked(value: int) -> int:
    if not INT_MIN <= value <= INT_MAX:
        raise CoreDomainError("Float to Int conversion out of range")
    return value


def _finite(x: float) -> float:
    if not math.isfinite(x):
        raise CoreDomainError("Float to Int conversion out of range")
    return x


def round_half_away(x: float) -> int:
    t = math.trunc(_finite(x))
    # x - trunc(x) is exact for every double, so no double-rounding at .5.
    if abs(x - t) >= 0.5:
        t += 1 if x > 0 else -1
    return _checked(t)


def _float_text(x: float) -> str:
    from .lang import _display
    return _display(float(x))


IMPLEMENTATIONS = {
    "intToString": lambda n: str(n),
    "floatToString": _float_text,
    "boolToString": lambda b: "true" if b else "false",
    "intDiv": int_div,
    "truncateToInt": lambda x: _checked(math.trunc(_finite(x))),
    "floorToInt": lambda x: _checked(math.floor(_finite(x))),
    "ceilToInt": lambda x: _checked(math.ceil(_finite(x))),
    "roundToInt": round_half_away,
}


def natives():
    from .lang import Native
    return {name: Native(params, result, IMPLEMENTATIONS[name])
            for name, (params, result) in SIGNATURES.items()}
