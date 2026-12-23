"""Unit tests for source checking and portable VBC 2 lowering."""
import unittest

from vanta.bytecode import CompileError, compile_source, native_signatures
from vanta.lang import ParseError, TypeError


def split_functions(vbc):
    lines = vbc.splitlines()
    assert lines[0] == "VANTA-BC 2"
    assert lines[-1] == "DONE"
    functions = {}
    header = instructions = None
    for line in lines[1:-1]:
        row = line.split()
        if row[0] == "FUNC":
            assert header is None
            header = row
            instructions = []
        elif row[0] == "END":
            assert header is not None
            functions[header[1]] = (header, instructions)
            header = instructions = None
        else:
            assert instructions is not None
            instructions.append(row)
    assert header is None
    return functions


class BytecodeCompilerTests(unittest.TestCase):
    def test_deterministic_portable_literal_encoding(self):
        source = 'fn main() { print("a b\\n☃"); print(""); print(1.25); print(true); }'
        result = compile_source(source)
        self.assertEqual(result, compile_source(source))
        header, code = split_functions(result)["main"]
        self.assertEqual(header, ["FUNC", "main", "0", "0", "Unit"])
        self.assertEqual(code, [
            ["PUSHS", "a b\n☃".encode().hex()], ["PRINT"], ["POP"],
            ["PUSHS", "-"], ["PRINT"], ["POP"],
            ["PUSHF", "1.25"], ["PRINT"], ["POP"],
            ["PUSHB", "1"], ["PRINT"], ["POP"], ["PUSHU"], ["RET"],
        ])

    def test_functions_arguments_and_native_calls(self):
        source = """
        fn add(a: Int, b: Int) -> Int { return a + b; }
        fn main() { print(add(2, 3)); print(sortInts([3, 1])); }
        """
        functions = split_functions(compile_source(source))
        self.assertEqual(functions["add"][0], ["FUNC", "add", "2", "2", "Int", "Int", "Int"])
        self.assertEqual(functions["add"][1][:4], [["LOAD", "0"], ["LOAD", "1"], ["ADD"], ["RET"]])
        code = functions["main"][1]
        self.assertIn(["CALL", "add", "2"], code)
        self.assertIn(["CALL", "sortInts", "1"], code)

    def test_for_uses_hidden_slots_and_backward_branch(self):
        source = """
        fn main() -> Int {
            var total = 0;
            var a = [1, 2, 3];
            for n in a { a = [99]; total = total + n; }
            return total;
        }
        """
        header, code = split_functions(compile_source(source))["main"]
        self.assertEqual(int(header[3]), 5)
        self.assertIn(["LOAD", "1"], code)
        self.assertIn(["STORE", "2"], code)
        self.assertIn(["STORE", "3"], code)
        self.assertIn(["STORE", "4"], code)
        self.assertIn(["LEN"], code)
        self.assertIn(["INDEX"], code)
        jump = next((i, int(op[1])) for i, op in enumerate(code) if op[0] == "JMP")
        self.assertLess(jump[1], jump[0])
        self.assertEqual(code[jump[1]], ["LOAD", "3"])

    def test_short_circuit_and_control_flow_targets(self):
        source = """
        fn main() {
            var n = 0;
            while n < 4 {
                if n != 1 && (2/0 == 4) { print(n); }
                else if n == 1 || (2/0 == 4) { print(1); }
                else { print(2); }
                n = n + 1;
            }
        }
        """
        _, code = split_functions(compile_source(source))["main"]
        for pc, row in enumerate(code):
            if row[0] in ("JMP", "JF", "JT"):
                target = int(row[1])
                self.assertTrue(0 <= target < len(code), (pc, row))
        self.assertIn(["PUSHB", "0"], code)
        self.assertIn(["PUSHB", "1"], code)
        self.assertTrue(any(row[0] == "JF" and int(row[1]) > code.index(["DIV"]) for row in code))
        self.assertTrue(any(row[0] == "JT" for row in code))

    def test_lexical_shadowing_initializer_reads_outer_variable(self):
        source = """
        fn main() -> Int {
            var x = 1;
            if true { let x = x + 5; print(x); }
            return x;
        }
        """
        _, code = split_functions(compile_source(source))["main"]
        load_outer = code.index(["LOAD", "0"])
        start = code[load_outer:load_outer+5]
        self.assertEqual(start, [["LOAD", "0"], ["PUSHI", "5"], ["ADD"], ["STORE", "1"], ["LOAD", "1"]])
        self.assertEqual(code[-4:-2], [["LOAD", "0"], ["RET"]])

    def test_static_errors_preserved_and_untrusted_rejected(self):
        sources = (
            'fn main() { let var1 = 1; var1 = 2; }',
            'fn main() { let apiKey = "hidden-example"; }',
            'fn main() { let raw = untrusted("x"); print(raw); }',
            'fn main() { __import__("os"); }',
            'fn main() { validate(untrusted("origin")); }',
            'fn main() { print(topInts([1,2], "2")); }',
            'fn main() -> Int { if true { return 1; } }',
        )
        for source in sources:
            with self.subTest(source=source), self.assertRaises(TypeError):
                compile_source(source)
        with self.assertRaises(ParseError):
            compile_source("fn main() {")

    def test_generated_operand_stack_stays_inside_loader_limit(self):
        source = "fn main() { let values = [" + ",".join("1" for _ in range(4097)) + "]; }"
        code = compile_source(source)
        self.assertIn("LISTFLAT 33", code)
        self.assertEqual(code.count("LIST 128"), 32)
        self.assertIn("LIST 1", code)

    def test_native_registry_is_fixed_and_signature_only(self):
        native = native_signatures()
        self.assertEqual(set(native), {"sortInts", "binarySearch", "topInts", "parallelSquares"})
        native.clear()
        self.assertEqual(len(native_signatures()), 4)

    def test_untrusted_type_lowering_without_printing(self):
        source = 'fn pass(x: UntrustedString) -> UntrustedString { return x; } fn main() { let y = pass(untrusted("x")); }'
        functions = split_functions(compile_source(source))
        self.assertEqual(functions["pass"][0][-2:], ["UntrustedString", "UntrustedString"])
        self.assertIn(["UNTRUST"], functions["main"][1])


if __name__ == "__main__":
    unittest.main()
