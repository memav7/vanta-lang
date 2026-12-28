"""Focused preview tests; absence of the native runtime is a failure, not a skip."""
from hashlib import sha256
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from examples.rules_preview import RULE, ReviewInput, ReviewPolicy
from vanta.embed import EmbedError


class RulesPreviewTests(unittest.TestCase):
    def test_all_input_combinations_and_reuse(self):
        digest = sha256(RULE.read_bytes()).hexdigest()
        with ReviewPolicy() as policy:
            for docs, verified, discrepancy in product((False, True), repeat=3):
                expected = ('MISSING_INFORMATION' if not (docs and verified)
                            else 'MANUAL_REVIEW' if discrepancy else 'READY_FOR_REVIEW')
                for _ in range(2):
                    result = policy.evaluate(ReviewInput(docs, verified, discrepancy))
                    self.assertEqual(result.route, expected)
                    self.assertEqual(result.policy_sha256, digest)

    def test_input_validation(self):
        for value in (None, 0, 1, 'true', [], 1.0):
            with self.subTest(value=value), self.assertRaises(TypeError):
                ReviewInput(value, True, False)
        with ReviewPolicy() as policy:
            with self.assertRaises(TypeError):
                policy.evaluate({'documents_complete': True})

    def test_no_result_after_close(self):
        policy = ReviewPolicy()
        policy.close()
        policy.close()
        with self.assertRaisesRegex(RuntimeError, 'closed'):
            policy.evaluate(ReviewInput(True, True, False))

    def run_alternate(self, body, return_type='Int'):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'policy.vanta'
            path.write_text(f'fn reviewRoute(a: Bool,b: Bool,c: Bool) -> {return_type} {{ {body} }} fn main() {{}}', encoding='utf8')
            with ReviewPolicy(path) as policy:
                return policy.evaluate(ReviewInput(True, True, False))

    def test_unknown_route_rejected(self):
        with self.assertRaisesRegex(RuntimeError, 'unexpected result'):
            self.run_alternate('return 99;')

    def test_wrong_type_rejected(self):
        with self.assertRaisesRegex(RuntimeError, 'unexpected result'):
            self.run_alternate('return true;', 'Bool')

    def test_guest_output_rejected(self):
        with self.assertRaisesRegex(RuntimeError, 'unexpected result'):
            self.run_alternate('print("guest output"); return 0;')

    def test_fuel_exhaustion_never_returns_route(self):
        with self.assertRaises(EmbedError):
            self.run_alternate('var i=0; while i < 1000000 { i=i+1; } return 0;')

    def test_source_limit(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'policy.vanta'
            path.write_bytes(b'x' * (256 * 1024 + 1))
            with self.assertRaisesRegex(ValueError, '256 KiB'):
                ReviewPolicy(path)
