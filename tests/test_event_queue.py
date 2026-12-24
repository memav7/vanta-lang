import concurrent.futures
from pathlib import Path
import tempfile
import unittest

from vanta.event_queue import EventQueue, QueueFull


class EventQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "events.db"
        self.now = 1000
        self.clock = lambda: self.now

    def queue(self):
        return EventQueue(self.path, capacity=8, max_payload=64, max_attempts=2, clock=self.clock)

    def test_restart_reclaim_stale_ack_dead(self):
        a = self.queue()
        self.assertTrue(a.put("job", b"hello"))
        self.assertFalse(a.put("job", b"hello"))
        with self.assertRaises(ValueError):
            a.put("job", b"other")
        first = a.claim(lease_seconds=1)
        b = self.queue()
        self.assertIsNone(b.claim())
        self.now += 1
        second = b.claim(lease_seconds=1)
        self.assertEqual(second.attempt, 2)
        self.assertFalse(a.finish(first, success=True))
        self.now += 1
        self.assertIsNone(a.claim())
        self.assertEqual(b.status("job"), "dead")
        self.assertFalse(b.finish(second, success=True))
        self.assertTrue(b.forget_terminal("job"))

    def test_capacity_and_retry(self):
        a = self.queue()
        for i in range(8):
            a.put(str(i), b"x")
        with self.assertRaises(QueueFull):
            a.put("extra", b"x")
        lease = a.claim()
        self.assertFalse(a.forget_terminal(lease.event_id))
        self.assertTrue(a.finish(lease, success=False))
        retry = a.claim()
        self.assertEqual(retry.event_id, lease.event_id)
        self.assertTrue(a.finish(retry, success=True))
        self.assertEqual(a.status(lease.event_id), "done")
        self.assertFalse(a.put(lease.event_id,b"x"))
        self.assertTrue(a.forget_terminal(lease.event_id))
        self.assertTrue(a.put("extra",b"x"))

    def test_parallel_claims(self):
        a = self.queue()
        b = self.queue()
        for i in range(8):
            a.put(str(i), b"x")
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            claims = [c for c in pool.map(lambda i: (a if i%2 else b).claim(), range(16)) if c]
        self.assertEqual(len(claims),8)
        self.assertEqual(len({c.event_id for c in claims}),8)
        for lease in claims:
            self.assertTrue(a.finish(lease,success=True))

    def test_policy_validation(self):
        a = self.queue()
        with self.assertRaises(ValueError):
            EventQueue(self.path, capacity=9)
        with self.assertRaises(ValueError):
            a.put("job", b"a"*65)
        with self.assertRaises(ValueError):
            a.claim(lease_seconds=0)
