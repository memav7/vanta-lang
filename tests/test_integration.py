import io
import unittest
from vanta.__main__ import native_library
from vanta.lang import run, check, Native, VantaError
from vanta.security import NetworkPolicy, ServiceRule

class IntegrationTests(unittest.TestCase):
    def test_language_native_compute(self):
        output = io.StringIO()
        run("fn main() { let xs = sortInts([9,2,4,1]); print(binarySearch(xs, 4)); print(topInts(xs, 2)); }",
            natives=native_library(), output=output)
        self.assertEqual(output.getvalue(), "2\n[9, 4]\n")

    def test_policy_native_requires_opaque_value(self):
        policy = NetworkPolicy({"credit": ServiceRule("api.example.com", paths=("/score",))})
        natives = {
            "approve": Native(("UntrustedString",), "ApprovedEndpoint", lambda v: policy.approve("credit",v.value)),
            "valid": Native(("ApprovedEndpoint",), "Bool", lambda e: policy._rule(e).host == "api.example.com")
        }
        output=io.StringIO()
        run('fn main() { print(valid(approve(untrusted("/score")))); }',natives=natives,output=output)
        self.assertEqual(output.getvalue(),"true\n")
        with self.assertRaises(VantaError):
            check('fn main() { print(valid("/score")); }',natives)
        with self.assertRaises(VantaError):
            run('fn main() { print(valid(approve(untrusted("/private")))); }',natives)
