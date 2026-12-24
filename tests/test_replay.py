import concurrent.futures
from pathlib import Path
import sqlite3
import tempfile
import unittest

from vanta.replay import LedgerUnavailable, ReplayLedger


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "nonce.db"
        self.now = 1000
        self.clock = lambda: self.now

    def test_restart_capacity_expiry(self):
        a = ReplayLedger(self.path, capacity=1, clock=self.clock)
        nonce = b"a" * 16
        self.assertTrue(a.consume("tenant", nonce, ttl=30))
        b = ReplayLedger(self.path, capacity=1, clock=self.clock)
        self.assertFalse(b.consume("tenant", nonce, ttl=30))
        with self.assertRaises(LedgerUnavailable):
            b.consume("other", nonce, ttl=30)
        self.now += 30
        self.assertTrue(b.consume("other", nonce, ttl=30))
        with self.assertRaises(ValueError):
            ReplayLedger(self.path, capacity=2)

    def test_concurrent_consumption(self):
        a = ReplayLedger(self.path, clock=self.clock)
        b = ReplayLedger(self.path, clock=self.clock)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda i: (a if i % 2 else b).consume("tenant", b"x"*16, ttl=30), range(24)))
        self.assertEqual(sum(results), 1)

    def test_validation_and_hash_storage(self):
        a = ReplayLedger(self.path, clock=self.clock)
        for scope, nonce, ttl in [("", b"a"*16, 1), ("tenant", b"x", 1), ("tenant", b"x"*16, 301)]:
            with self.assertRaises(ValueError):
                a.consume(scope, nonce, ttl=ttl)
        a.consume("tenant", b"secret nonce 123", ttl=1)
        with sqlite3.connect(self.path) as db:
            digest = db.execute("SELECT digest FROM replay_nonces").fetchone()[0]
        self.assertEqual(len(digest), 32)
        self.assertNotIn(b"secret nonce", digest)
