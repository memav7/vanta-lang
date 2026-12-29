"""The reserved names listed in docs/GA-SIGNOFF.md must match the compiler.

The list is a 1.0 compatibility promise: adding a reserved name later can
break user source. This test fails if a native is added or removed without
updating the documented list, or if a listed name is not actually rejected.
"""
from pathlib import Path
import re
import unittest

from vanta import aot, lang, structured

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "GA-SIGNOFF.md"


def section(text, heading):
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not match:
        raise AssertionError(f"missing section {heading!r} in {DOC.name}")
    return match.group(1)


def documented_functions():
    rows = [line for line in section(DOC.read_text(), "Reserved function names").splitlines()
            if line.startswith("| ") and not line.startswith("| Group")]
    names = []
    for row in rows:
        names.extend(re.findall(r"`([A-Za-z_][A-Za-z0-9_]*)`", row.split("|")[2]))
    return names


def compiler_functions():
    names = set(lang._BUILTINS) | set(structured.SIGNATURES) | set(aot.signatures())
    return {n for n in names if not n.startswith("__v8_")}


class ReservedNames(unittest.TestCase):
    def test_documented_function_names_match_compiler(self):
        documented = documented_functions()
        self.assertEqual(len(documented), len(set(documented)), "duplicate names in the table")
        compiler = compiler_functions()
        self.assertEqual(sorted(set(documented) - compiler), [], "documented but not reserved")
        self.assertEqual(sorted(compiler - set(documented)), [], "reserved but not documented")

    def test_documented_type_names_match_compiler(self):
        text = section(DOC.read_text(), "Reserved type names")
        documented = set(re.findall(r"`([A-Za-z_][A-Za-z0-9_]*)`", text))
        self.assertEqual(documented, set(structured.BUILTIN_TYPES) | {"T"})

    def test_every_documented_function_name_is_rejected(self):
        for name in documented_functions():
            source = f"fn {name}() -> Int {{ return 1; }}\nfn main() {{ print(1); }}\n"
            with self.subTest(name=name):
                with self.assertRaisesRegex(Exception, "reserved"):
                    lang.check(source, aot.signatures())


if __name__ == "__main__":
    unittest.main()
