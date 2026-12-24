import concurrent.futures
import contextlib
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest

from vanta.database import DatabaseError
from vanta.db_pool import PoolTimeout, SQLiteReadPool


@unittest.skipUnless(sqlite3.threadsafety == 3, "requires serialized SQLite")
class PoolTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "ledger?example.sqlite"
        with contextlib.closing(sqlite3.connect(self.path)) as conn:
            conn.execute("CREATE TABLE ledger(id INTEGER, name TEXT)")
            conn.executemany("INSERT INTO ledger VALUES (?, ?)",
                             [(i, f"customer{i}") for i in range(1, 6)])
            conn.commit()

    def pool(self, **kwargs):
        pool = SQLiteReadPool(self.path, **kwargs)
        self.addCleanup(pool.close)
        pool.register_read("all", "SELECT id, name FROM ledger ORDER BY id",
                           (), (("id", int), ("name", str)))
        pool.register_read("by_name", "SELECT id FROM ledger WHERE name = ?",
                           (str,), (("id", int),))
        return pool

    def wait_for(self, predicate):
        deadline = time.monotonic() + 2
        while not predicate():
            if time.monotonic() >= deadline:
                self.fail("timed out waiting for pool state")
            time.sleep(.001)

    def test_seal_and_connection_reuse(self):
        pool = self.pool(capacity=1)
        self.assertEqual(pool.stats().created, 0)
        with self.assertRaises(DatabaseError):
            pool.read("all")
        pool.seal()
        self.assertEqual(pool.read("by_name", ["customer4"]), ((4,),))
        self.assertEqual(pool.read("by_name", ["' OR 1=1 --"]), ())
        self.assertEqual(pool.stats().created, 1)
        self.assertEqual(pool.stats().idle, 1)
        with self.assertRaises(DatabaseError):
            pool.read("by_name", [True])
        with self.assertRaises(DatabaseError):
            pool.read("SELECT * FROM ledger")
        with self.assertRaises(DatabaseError):
            pool.register_read("new", "SELECT 1", (), (("1", int),))
        pool.close()
        pool.close()
        self.assertTrue(pool.stats().closed)
        self.assertEqual(pool.stats().allocated, 0)
        with self.assertRaises(DatabaseError):
            pool.read("all")

    def test_configuration_validation(self):
        for args in ({"capacity": True}, {"capacity": 33}, {"max_waiters": -1},
                     {"wait_timeout": float("nan")}, {"query_timeout": float("inf")},
                     {"query_timeout": False}):
            with self.subTest(args=args), self.assertRaises(DatabaseError):
                self.pool(**args)
        for database in (":memory:", "file:example.db", self.directory.name,
                         str(self.path) + ".missing"):
            with self.subTest(database=database), self.assertRaises(DatabaseError):
                SQLiteReadPool(database)

    def test_early_exit_and_immutable_batches(self):
        pool = self.pool(capacity=1)
        pool.seal()
        with pool.stream("all", batch_size=1) as rows:
            self.assertEqual(next(rows), ((1, "customer1"),))
            self.assertEqual(pool.stats().idle, 0)
        self.assertEqual(pool.stats().idle, 1)
        with self.assertRaises(StopIteration):
            next(rows)
        self.assertEqual(len(pool.read("all")), 5)
        self.assertEqual(pool.stats().created, 1)

    def test_schema_limits_and_denials_discard(self):
        pool = self.pool(capacity=1)
        pool.register_read("wrong_column", "SELECT id FROM ledger", (), (("bad", int),))
        pool.register_read("wrong_type", "SELECT name FROM ledger", (), (("name", int),))
        pool.register_read("extension", "SELECT load_extension('denied')", (), (("v", int),))
        pool.register_read("write", "WITH x AS (SELECT 1) DELETE FROM ledger", (),
                           (("id", int),))
        pool.seal()
        for operation in ("wrong_column", "wrong_type", "extension", "write"):
            with self.subTest(operation=operation), self.assertRaises(DatabaseError) as caught:
                pool.read(operation)
            self.assertNotIn("denied", str(caught.exception))
            self.assertEqual(pool.stats().allocated, 0)
        # Each failed operation above taints and closes its lease.
        self.assertEqual(pool.stats().discarded, 4)
        for limits in ({"max_rows": 2}, {"max_bytes": 10}):
            with self.assertRaises(DatabaseError):
                pool.read("all", **limits)
            self.assertEqual(pool.stats().allocated, 0)
        self.assertEqual(len(pool.read("all")), 5)
        self.assertEqual(pool.stats().idle, 1)

    def test_caught_iterator_error_and_wrong_thread_discard(self):
        pool = self.pool(capacity=1)
        pool.seal()
        with pool.stream("all", max_rows=1, batch_size=1) as rows:
            next(rows)
            with self.assertRaisesRegex(DatabaseError, "row limit"):
                next(rows)
        self.assertEqual(pool.stats().allocated, 0)
        with pool.stream("all") as rows:
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                with self.assertRaisesRegex(DatabaseError, "owning thread"):
                    executor.submit(next, rows).result(timeout=2)
        self.assertEqual(pool.stats().allocated, 0)
        self.assertEqual(pool.stats().discarded, 2)

    def test_wait_deadline_and_waiter_cap(self):
        pool = self.pool(capacity=1, max_waiters=1, wait_timeout=.25)
        pool.seal()
        with pool.stream("all") as rows, concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            future = executor.submit(pool.read, "all")
            self.wait_for(lambda: pool.stats().waiting == 1)
            with self.assertRaisesRegex(PoolTimeout, "waiter limit"):
                pool.read("all")
            with self.assertRaisesRegex(PoolTimeout, "deadline"):
                future.result(timeout=2)
            self.assertEqual(pool.stats().waiting, 0)
            self.assertEqual(pool.stats().allocated, 1)
        self.assertEqual(pool.stats().idle, 1)

    def test_waiter_reuses_released_slot(self):
        pool = self.pool(capacity=1, wait_timeout=2)
        pool.seal()
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            with pool.stream("all"):
                future = executor.submit(pool.read, "all")
                self.wait_for(lambda: pool.stats().waiting == 1)
            self.assertEqual(len(future.result(timeout=2)), 5)
        self.assertEqual(pool.stats().created, 1)

    def test_close_suspends_new_work_and_retires_active_lease(self):
        pool = self.pool(capacity=1, wait_timeout=2)
        pool.seal()
        with pool.stream("all") as rows, concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(pool.read, "all")
            self.wait_for(lambda: pool.stats().waiting == 1)
            pool.close()
            with self.assertRaisesRegex(DatabaseError, "closed"):
                future.result(timeout=2)
            self.assertEqual(len(next(rows)), 5)
            self.assertEqual(pool.stats().allocated, 1)
        self.assertEqual(pool.stats().allocated, 0)
        self.assertEqual(pool.stats().discarded, 1)

    def test_concurrent_reads_never_exceed_capacity(self):
        pool = self.pool(capacity=2, max_waiters=32)
        pool.seal()
        barrier = threading.Barrier(8)

        def query(_):
            barrier.wait(timeout=2)
            for i in range(1, 6):
                self.assertEqual(pool.read("by_name", [f"customer{i}"]), ((i,),))
                self.assertLessEqual(pool.stats().allocated, 2)

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
            list(executor.map(query, range(8)))
        self.assertLessEqual(pool.stats().created, 2)
        self.assertEqual(pool.stats().idle, pool.stats().allocated)
        self.assertEqual(pool.stats().waiting, 0)

    def test_failed_connection_releases_reservation(self):
        pool = self.pool(capacity=1)
        pool.seal()
        moved = self.path.with_suffix(".backup")
        os.rename(self.path, moved)
        try:
            with self.assertRaises(DatabaseError) as caught:
                pool.read("all")
            self.assertEqual(str(caught.exception), "database pool connection failed")
            self.assertEqual(pool.stats().allocated, 0)
        finally:
            os.rename(moved, self.path)
        self.assertEqual(len(pool.read("all")), 5)

    def test_expensive_query_interrupted(self):
        pool = self.pool(capacity=1, query_timeout=.01)
        pool.register_read("expensive", "WITH RECURSIVE seq(x) AS (SELECT 1 UNION ALL "
                           "SELECT x+1 FROM seq WHERE x<100000000) SELECT sum(x) AS n FROM seq",
                           (), (("n", int),))
        pool.seal()
        with self.assertRaisesRegex(DatabaseError, "database query failed|deadline"):
            pool.read("expensive")
        self.assertEqual(pool.stats().allocated, 0)


if __name__ == "__main__":
    unittest.main()
