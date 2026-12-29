"""Real SQLite integration and explicit fake DB-API provider contract tests."""
from contextlib import closing
import importlib.util
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from vanta.database import ConnectionProfile, DatabaseError, DatabaseRegistry


class SQLiteIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / "demo.db")
        with closing(sqlite3.connect(self.path)) as conn:
            conn.executescript("""
                CREATE TABLE ledger (id INTEGER PRIMARY KEY, merchant INTEGER NOT NULL, amount INTEGER NOT NULL,
                                     note TEXT NOT NULL);
                INSERT INTO ledger VALUES (1,7,100,'a'), (2,8,400,'b'), (3,7,250,'c'), (4,7,40,'d');
            """)
            conn.commit()
        self.registry = DatabaseRegistry()
        self.registry.add_profile(ConnectionProfile("analytics", "sqlite", self.path))
        self.registry.add_profile(ConnectionProfile("ledger", "sqlite", self.path, read_only=False))
        for name in ("analytics", "ledger"):
            self.registry.register_read(name, "merchant_amounts",
                "SELECT amount FROM ledger WHERE merchant=? ORDER BY id", (int,), (("amount", int),))
            self.registry.register_read(name, "find_note",
                "SELECT id FROM ledger WHERE note=?", (str,), (("id", int),))
        self.registry.register_write("ledger","insert","INSERT INTO ledger VALUES (?,?,?,?)",
                                     (int, int, int, str))

    def test_real_stream_parameterized_and_schema(self):
        rows = self.registry.read("analytics","merchant_amounts",(7,))
        self.assertEqual(rows, ((100,), (250,), (40,)))
        batches = list(self.registry.read_stream("analytics","merchant_amounts", (7,), batch_size=2))
        self.assertEqual(batches, [((100,), (250,)), ((40,),)])
        self.assertEqual(self.registry.read("analytics","find_note", ("' OR 1=1 --",)), ())
        with self.assertRaises(DatabaseError):
            self.registry.read("analytics","merchant_amounts",("7",))
        with self.assertRaises(DatabaseError):
            self.registry.read("analytics","merchant_amounts",(True,))
        self.registry.register_read("analytics","wrong","SELECT amount AS renamed FROM ledger", (), (("amount", int),))
        with self.assertRaises(DatabaseError):
            self.registry.read("analytics","wrong")
        self.registry.register_read("analytics","wrong_type","SELECT note FROM ledger", (), (("note",int),))
        with self.assertRaises(DatabaseError):
            self.registry.read("analytics","wrong_type")

    def test_limits_and_close(self):
        with self.assertRaises(DatabaseError):
            self.registry.read("analytics","merchant_amounts",(7,),max_rows=2)
        with self.assertRaises(DatabaseError):
            self.registry.read("analytics","merchant_amounts",(7,),max_bytes=31)
        with self.assertRaises(DatabaseError):
            list(self.registry.read_stream("analytics","merchant_amounts",(7,),batch_size=0))
        # A closed partially-consumed iterator releases SQLite cursor and connection.
        with closing(self.registry.read_stream("analytics","merchant_amounts",(7,),batch_size=1)) as stream:
            self.assertEqual(next(stream), ((100,),))
        self.assertEqual(self.registry.execute("ledger","insert",(5,7,9,"e")),1)

    def test_default_readonly_write_denial_and_named_operations(self):
        with self.assertRaises(DatabaseError):
            self.registry.register_write("analytics","remove","DELETE FROM ledger WHERE id=?", (int,))
        with self.assertRaises(DatabaseError):
            self.registry.read("analytics","SELECT amount FROM ledger")
        with self.assertRaises(DatabaseError):
            self.registry.execute("analytics","remove")
        with self.assertRaises(DatabaseError):
            self.registry.register_read("analytics","bad","SELECT 1; DROP TABLE ledger", (), (("x",int),))
        # WITH does not automatically imply read-only; the actual SQLite authorizer
        # and mode=ro enforce this on the registered operation.
        self.registry.register_read("analytics","cte_write",
            "WITH target AS (SELECT id FROM ledger) DELETE FROM ledger WHERE id IN target RETURNING id",
            (), (("id",int),))
        with self.assertRaises(DatabaseError):
            self.registry.read("analytics","cte_write")
        self.registry.register_read("analytics","attach","SELECT load_extension('anything')", (), (("x",int),))
        with self.assertRaises(DatabaseError):
            self.registry.read("analytics","attach")
        self.assertEqual(len(self.registry.read("analytics","merchant_amounts",(7,))),3)

    def test_transaction_atomic_rollback_commit_and_failed_state(self):
        with self.registry.transaction("ledger") as tx:
            self.assertEqual(tx.execute("insert",(5,7,60,"e")),1)
            self.assertEqual(tx.execute("insert",(6,7,70,"f")),1)
        self.assertEqual(self.registry.read("ledger","merchant_amounts",(7,))[-2:],((60,), (70,)))
        with self.assertRaises(DatabaseError):
            tx.execute("insert",(7,7,90,"g"))
        with self.assertRaises(DatabaseError):
            with self.registry.transaction("ledger") as tx:
                tx.execute("insert",(7,7,90,"g"))
                # Even if a write error is caught by the host, this transaction is poisoned.
                with self.assertRaises(DatabaseError):
                    tx.execute("insert",(6,7,99,"dup"))
        self.assertEqual(self.registry.read("ledger","merchant_amounts",(7,))[-2:],((60,), (70,)))

    def test_profile_validation(self):
        for profile in [
            ConnectionProfile("junk","sqlite","file:test?mode=rw"),
            ConnectionProfile("junk","sqlite",self.path,host="somewhere"),
            ConnectionProfile("junk","sqlite",self.path,credential="some_ref"),
            ConnectionProfile("junk","unknown",self.path),
            ConnectionProfile("junk","sqlite",self.path,statement_timeout=0),
        ]:
            with self.assertRaises(DatabaseError):
                self.registry.add_profile(profile)

    def test_sealed_registry_preserves_registered_capabilities(self):
        self.registry.seal()
        self.registry.seal()
        self.assertEqual(self.registry.read("analytics", "merchant_amounts", (7,)),
                         ((100,), (250,), (40,)))
        with self.assertRaisesRegex(DatabaseError, "sealed"):
            self.registry.add_profile(ConnectionProfile("extra", "sqlite", self.path))
        with self.assertRaisesRegex(DatabaseError, "sealed"):
            self.registry.register_read("analytics", "new", "SELECT 1 AS x", (), (("x", int),))
        with self.assertRaisesRegex(DatabaseError, "sealed"):
            self.registry.register_driver("other", lambda *_: None)

    def test_transaction_deadline_rolls_back_before_commit(self):
        with patch("vanta.database.time.monotonic", return_value=100.0) as clock:
            with self.assertRaisesRegex(DatabaseError, "deadline"):
                with self.registry.transaction("ledger") as tx:
                    self.assertEqual(tx.execute("insert", (5, 7, 60, "e")), 1)
                    clock.return_value = 106.0
        self.assertEqual(self.registry.read("ledger", "merchant_amounts", (7,)),
                         ((100,), (250,), (40,)))

    def test_write_policy_blocks_system_table_modification(self):
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute("CREATE TABLE sequence_test (id INTEGER PRIMARY KEY AUTOINCREMENT, val INTEGER)")
            conn.commit()
        self.registry.register_write("ledger", "auto_insert", "INSERT INTO sequence_test(val) VALUES (?)", (int,))
        self.registry.register_write("ledger", "tamper_sequence", "UPDATE sqlite_sequence SET seq=?", (int,))
        self.assertEqual(self.registry.execute("ledger", "auto_insert", (1,)), 1)
        with self.assertRaises(DatabaseError):
            self.registry.execute("ledger", "tamper_sequence", (100,))
        self.assertEqual(self.registry.execute("ledger", "auto_insert", (2,)), 1)
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute("SELECT id FROM sequence_test ORDER BY id").fetchall(), [(1,), (2,)])

    def test_sqlite_build_without_loadable_extension_api(self):
        # Several macOS Python builds omit the optional extension API.
        original = sqlite3.connect
        class WithoutExtensionAPI:
            def __init__(self, *args, **kwargs):
                self._connection = original(*args, **kwargs)
            def __getattr__(self, name):
                if name == "enable_load_extension":
                    raise AttributeError(name)
                return getattr(self._connection, name)
        with patch("vanta.database.sqlite3.connect", side_effect=WithoutExtensionAPI):
            self.assertEqual(self.registry.read("analytics", "merchant_amounts", (7,)),
                             ((100,), (250,), (40,)))
            self.registry.register_read("analytics", "extension", "SELECT load_extension('x') AS x", (), (("x", int),))
            with self.assertRaises(DatabaseError):
                self.registry.read("analytics", "extension")


class FakeDriverContract(unittest.TestCase):
    """No vendor integration is exercised here; this is an adapter contract."""
    def test_extension_registry_and_redacted_errors(self):
        events = []
        marker = "generated-credential-" + str(id(events))

        class Cursor:
            description = [("amount",)]
            rowcount = -1
            def execute(self, sql, args):
                events.append(("execute",sql,args))
                if args==(9,):
                    raise RuntimeError(marker)
                self.rows = [(12,), (34,)]
            def fetchmany(self, n):
                rows, self.rows = self.rows[:n], self.rows[n:]
                return rows
            def close(self):
                events.append(("cursor_close",))

        class Connection:
            def cursor(self):
                return Cursor()
            def rollback(self):
                events.append(("rollback",))
            def close(self):
                events.append(("close",))

        def connect(profile, secret, writable):
            self.assertEqual(profile.host, "trusted-db.internal")
            self.assertEqual(secret, {"user":"operator","password":marker})
            self.assertFalse(writable)
            events.append(("connect",))
            return Connection()

        registry = DatabaseRegistry(lambda ref: {"user":"operator","password":marker})
        registry.register_driver("fake", connect, transactions=True, paramstyle="qmark")
        profile = ConnectionProfile("named","fake","db","trusted-db.internal",3210,credential="operator_ref")
        self.assertNotIn("operator_ref",repr(profile))
        registry.add_profile(profile)
        registry.register_read("named","query","SELECT amount FROM x WHERE k=?", (int,), (("amount",int),))
        self.assertEqual(registry.read("named","query",(8,)),((12,),(34,)))
        self.assertIn(("execute","SELECT amount FROM x WHERE k=?",(8,)),events)
        self.assertEqual(events[-3:],[("cursor_close",),("rollback",),("close",)])
        with self.assertRaises(DatabaseError) as exc:
            registry.read("named","query",(9,))
        self.assertNotIn(marker,str(exc.exception))
        self.assertEqual(events[-3:],[("cursor_close",),("rollback",),("close",)])

    def test_mysql_passes_only_the_verifying_tls_context(self):
        # PyMySQL replaces a supplied SSL context when ssl_verify_cert or
        # ssl_verify_identity is also given, dropping the profile's CA file.
        # Found by tests/test_live_databases.py against a private CA.
        import ssl
        from types import SimpleNamespace
        from vanta import database
        calls = []
        class Cursor:
            def execute(self, sql): calls.append(("execute", sql))
            def close(self): pass
        class Conn:
            def cursor(self): return Cursor()
            def close(self): pass
        fake = SimpleNamespace(connect=lambda **kw: calls.append(("connect", kw)) or Conn())
        profile = ConnectionProfile("m","mysql","app","db.example",credential="ref")
        with patch("vanta.database.importlib.import_module", return_value=fake):
            database._mysql(profile, {"user":"u","password":"p"}, False)
        kwargs = calls[0][1]
        self.assertNotIn("ssl_verify_cert", kwargs)
        self.assertNotIn("ssl_verify_identity", kwargs)
        self.assertNotIn("ssl_ca", kwargs)
        self.assertIsInstance(kwargs["ssl"], ssl.SSLContext)
        self.assertTrue(kwargs["ssl"].check_hostname)
        self.assertEqual(kwargs["ssl"].verify_mode, ssl.CERT_REQUIRED)
        self.assertIn(("execute","SET SESSION TRANSACTION READ ONLY"), calls)

    def test_optional_driver_status_and_missing_module(self):
        registry = DatabaseRegistry(lambda ref: {"user":"operator","password":"test_dummy"})
        status={d.name:d for d in registry.driver_status()}
        self.assertTrue(status["sqlite"].installed)
        self.assertIn("verified local",status["sqlite"].integration)
        for name in ("starrocks","sqlserver","oracle","clickhouse","databricks","duckdb"):
            self.assertIn(name,status)
            self.assertIn("not verified",status[name].integration)
        for name in ("postgresql","postgres","mysql","mariadb"):
            self.assertIn("live TLS integration tested",status[name].integration)
        registry.add_profile(ConnectionProfile("remote","postgresql","app","db.example",credential="named"))
        registry.register_read("remote","read","SELECT amount FROM ledger", (), (("amount",int),))
        with patch("vanta.database.importlib.util.find_spec",return_value=None):
            with self.assertRaisesRegex(DatabaseError,"driver unavailable"):
                registry.read("remote","read")

    def test_remote_configuration_and_resolution_failures(self):
        registry=DatabaseRegistry(lambda ref: (_ for _ in ()).throw(RuntimeError("sensitive diagnostic")))
        for bad in (
            ConnectionProfile("remote","mysql","app","https://db.example",credential="ref"),
            ConnectionProfile("remote","mysql","app","db.example;secret=x",credential="ref"),
            ConnectionProfile("remote","sqlserver","dsn;Password=secret",credential="ref"),
            ConnectionProfile("remote","starrocks","db","db.example",credential="ref",read_only=False),
        ):
            with self.assertRaises(DatabaseError):
                registry.add_profile(bad)
        # Trusted fake avoids dependency on the optional vendor module.
        registry.register_driver("fake",lambda *args: None)
        registry.add_profile(ConnectionProfile("remote","fake","app","db.example",credential="ref"))
        registry.register_read("remote","read","SELECT amount FROM ledger", (), (("amount",int),))
        with self.assertRaises(DatabaseError) as exc:
            registry.read("remote","read")
        self.assertNotIn("sensitive diagnostic",str(exc.exception))


@unittest.skipUnless(importlib.util.find_spec("duckdb") is not None, "optional DuckDB driver unavailable")
class DuckDBIntegration(unittest.TestCase):
    def test_real_read_and_external_access_disabled(self):
        import duckdb
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "analytics.duckdb"
            with closing(duckdb.connect(str(path))) as conn:
                conn.execute("CREATE TABLE metric (id BIGINT, amount BIGINT)")
                conn.execute("INSERT INTO metric VALUES (1, 10), (2, 20)")
            csv = Path(temp) / "external.csv"
            csv.write_text("id\n1\n", encoding="utf-8")
            registry = DatabaseRegistry()
            registry.add_profile(ConnectionProfile("analytics", "duckdb", str(path)))
            registry.register_read("analytics", "amount", "SELECT amount FROM metric WHERE id=?", (int,), (("amount", int),))
            registry.register_read("analytics", "external", "SELECT id FROM read_csv_auto(?)", (str,), (("id", int),))
            registry.seal()
            self.assertEqual(registry.read("analytics", "amount", (2,)), ((20,),))
            with self.assertRaises(DatabaseError):
                registry.read("analytics", "external", (str(csv),))


if __name__ == "__main__":
    unittest.main()
