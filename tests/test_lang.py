import io
import unittest

from vanta.lang import Native, ParseError, RuntimeError, TypeError, UntrustedString, check, run


class LanguageTests(unittest.TestCase):
    def test_functions_loops_inference_and_output(self):
        source = """
        fn sum(xs: List<Int>) -> Int {
            var total = 0;
            for item in xs { total = total + item; }
            return total;
        }
        fn main() -> Int {
            let xs: List<Int> = [2, 4, 6];
            let n = sum(xs);
            print(n);
            return n;
        }
        """
        output = io.StringIO()
        self.assertEqual(run(source, output=output), 12)
        self.assertEqual(output.getvalue(), "12\n")

    def test_immutability_and_scope(self):
        with self.assertRaisesRegex(TypeError, "immutable"):
            check("fn main() { let x = 1; x = 2; }")
        self.assertEqual(run("""
        fn main() -> Int {
            var x = 1;
            if true { let x = 9; print(x); }
            while x < 3 { x = x + 1; }
            return x;
        }""", output=io.StringIO()), 3)
        with self.assertRaisesRegex(TypeError, "immutable"):
            check("fn f(x: Int) { x = 8; } fn main() { f(2); }")

    def test_static_type_diagnostics(self):
        for source in (
            'fn main() { let x: Int = "x"; }',
            'fn main() { let x = [1, "s"]; }',
            'fn main() { if 1 {} }',
            'fn f(x: Int) -> Int { if x == 1 {return 1;} } fn main() {}',
            'fn f(x: Int) {} fn main() {f("str");}',
            'fn main() { let x = [1]; x["bad"]; }',
        ):
            with self.subTest(source=source), self.assertRaises(TypeError):
                check(source)

    def test_conditional_return_and_short_circuit(self):
        source = """
        fn f(x: Int) -> Bool { if x != 0 {return true;} else { return false; } }
        fn main() -> Bool { return f(1) || (1/0 == 1); }
        """
        self.assertTrue(run(source))
        self.assertEqual(run("fn main() -> Int { return -9223372036854775808; }"), -(2**63))

    def test_list_and_native_opaque_types(self):
        observed = []
        def validate(raw):
            self.assertIsInstance(raw, UntrustedString)
            return ("approved", raw.value)
        def approved_sink(handle):
            observed.append(handle)
            return 42
        natives = {
            "validate": Native(("UntrustedString",), "TrustedDestination", validate),
            "sink": Native(("TrustedDestination",), "Int", approved_sink),
            "arr": Native((), "List[Int]", lambda: [1, 3, 2])
        }
        source = """
        fn main() -> Int {
            let raw = untrusted("origin");
            let target = validate(raw);
            let data = arr();
            return sink(target) + data[1];
        }
        """
        self.assertEqual(run(source, natives=natives), 45)
        self.assertEqual(observed, [("approved", "origin")])
        self.assertEqual(run("fn main() -> List[Int] { return []; }"), ())
        with self.assertRaisesRegex(TypeError, "TrustedDestination"):
            check('fn main() { sink(untrusted("origin")); }', natives)
        with self.assertRaisesRegex(TypeError, "printing"):
            check('fn main() { print(validate(untrusted("origin"))); }', natives)
        with self.assertRaisesRegex(TypeError, "printing"):
            check('fn main() { print(untrusted("secret")); }')
        with self.assertRaisesRegex(TypeError, "operator"):
            check('fn main() { let x = untrusted("secret") + "suffix"; }')

    def test_resource_limits_and_failures(self):
        with self.assertRaisesRegex(RuntimeError, "budget"):
            run("fn main() { while true {} }", max_steps=16)
        with self.assertRaisesRegex(RuntimeError, "zero"):
            run("fn main() { print(2/0); }")
        with self.assertRaisesRegex(RuntimeError, "overflow"):
            run("fn main() { print(9223372036854775807 + 1); }")
        with self.assertRaisesRegex(RuntimeError, "out of bounds"):
            run("fn main() { print([1, 2][2]); }")
        with self.assertRaises(ParseError):
            check("fn main() { @ }")
        with self.assertRaises(ParseError):
            check("fn main() {")
        with self.assertRaises(TypeError):
            check('fn main() { __import__("os"); }')

    def test_native_result_validation_and_masked_failure(self):
        natives = {"f": Native((), "Int", lambda: "not int")}
        with self.assertRaisesRegex(RuntimeError, "native result"):
            run("fn main() { f(); }", natives)
        def fail():
            raise ValueError("privileged secret")
        with self.assertRaisesRegex(RuntimeError, "^native capability f failed$"):
            run("fn main() { f(); }", {"f": Native((), "Unit", fail)})

    def test_credential_heuristic_never_echoes_value(self):
        sensitive = "synthetic-example-only"
        for source in (
            f'fn main() {{ let apiKey = "{sensitive}"; }}',
            f'fn main() {{ let password = "{sensitive}"; }}',
            f'fn main() {{ var access_token = untrusted("input"); access_token = "{sensitive}"; }}',
            'fn main() { print("-----BEGIN PRIVATE KEY-----"); }',
            f'fn main() {{ print("Bearer {sensitive}"); }}',
        ):
            with self.subTest(source=source), self.assertRaisesRegex(TypeError, "SEC-003") as failure:
                check(source)
            self.assertNotIn(sensitive, str(failure.exception))
        self.assertEqual(run('fn main() -> String { let field = "example"; return field; }'), "example")
        with self.assertRaisesRegex(TypeError, "printing"):
            check('fn main() { print([untrusted("x")]); }')

    def test_ast_and_types(self):
        ast = check("fn main() -> Int { return 2 * 4 + 1; }")
        self.assertEqual(ast["main"].result, "Int")
        self.assertEqual(run("fn main() -> Int { return 2 * 4 + 1; }"), 9)
        self.assertEqual(run("fn main() -> List<Int> { let a: List<Int> = [1,2]; return a; }"), (1,2))


if __name__ == "__main__":
    unittest.main()
