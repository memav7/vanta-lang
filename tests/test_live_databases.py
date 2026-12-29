"""Live vendor integration: vanta.database and vanta.nosql against real servers.

Runs only when VANTA_LIVE_DB=1. Start the servers with ``bash ci/live-db.sh
start`` and source ``runtime/build/live-db/env.sh`` first; CI does this in the
``live-databases`` job. Each server requires TLS with a certificate for
"localhost" from a CA generated per run (VANTA_LIVE_CA). The tests check what
the adapters promise: verified TLS, parameter binding, typed results,
server-side read-only sessions, transactions, timeouts, limits, and error
messages that never carry credentials or driver details.
"""
from datetime import date
from decimal import Decimal
import os
import time
import unittest

from vanta.database import ConnectionProfile, DatabaseError, DatabaseRegistry
from vanta.nosql import NoSQLProfile, NoSQLRegistry

LIVE = os.environ.get("VANTA_LIVE_DB") == "1"
ENV = os.environ
skip_unless_live = unittest.skipUnless(LIVE, "set VANTA_LIVE_DB=1 after ci/live-db.sh start")

ROWS = [(1, 7, 100, "a", Decimal("1.50"), date(2026, 1, 2)),
        (2, 8, 400, "b", Decimal("2.00"), date(2026, 1, 3)),
        (3, 7, 250, "c", Decimal("3.25"), date(2026, 1, 4))]
COLUMNS = (("id", int), ("amount", int), ("note", str), ("price", Decimal), ("created", date))


def credentials(password):
    return lambda _ref: {"user": "vanta", "password": password}


class SQLVendor:
    """Shared checks; subclasses name the driver, port and vendor SQL."""
    driver = ""
    port_env = ""
    sleep_sql = ""
    read_only_sql = ""
    read_only_value = None

    @classmethod
    def connect_raw(cls):
        raise NotImplementedError

    @classmethod
    def setUpClass(cls):
        cls.port = int(ENV[cls.port_env])
        cls.password = ENV["VANTA_LIVE_PASSWORD"]
        conn = cls.connect_raw()
        try:
            cur = conn.cursor()
            cur.execute("DROP TABLE IF EXISTS ledger")
            cur.execute("CREATE TABLE ledger (id INTEGER PRIMARY KEY, merchant INTEGER NOT NULL, "
                        "amount BIGINT NOT NULL, note VARCHAR(64) NOT NULL, "
                        "price DECIMAL(10,2) NOT NULL, created DATE NOT NULL)")
            for row in ROWS:
                cur.execute("INSERT INTO ledger VALUES (%s,%s,%s,%s,%s,%s)", row)
            conn.commit()
        finally:
            conn.close()

    def profile(self, name, *, host="localhost", ca=None, read_only=True, statement_timeout=5):
        return ConnectionProfile(name, self.driver, "vanta", host=host, port=self.port,
                                 credential="live", read_only=read_only,
                                 statement_timeout=statement_timeout,
                                 ca_file=ca or ENV["VANTA_LIVE_CA"])

    def registry(self, password=None, **profile):
        reg = DatabaseRegistry(credentials(password or self.password))
        reg.add_profile(self.profile("db", **profile))
        reg.register_read("db", "by_merchant",
                          "SELECT id, amount, note, price, created FROM ledger WHERE merchant=%s ORDER BY id",
                          (int,), COLUMNS)
        return reg

    def test_tls_parameterized_typed_read(self):
        reg = self.registry()
        self.assertEqual(reg.read("db", "by_merchant", (7,)),
                         tuple((r[0], r[2], r[3], r[4], r[5]) for r in ROWS if r[1] == 7))
        reg.register_read("db", "by_note", "SELECT id FROM ledger WHERE note=%s", (str,), (("id", int),))
        self.assertEqual(reg.read("db", "by_note", ("' OR '1'='1",)), ())
        with self.assertRaises(DatabaseError):
            reg.read("db", "by_merchant", ("7",))

    def test_streaming_batches_and_row_limit(self):
        reg = self.registry()
        batches = list(reg.read_stream("db", "by_merchant", (7,), batch_size=1))
        self.assertEqual([len(b) for b in batches], [1, 1])
        with self.assertRaises(DatabaseError):
            reg.read("db", "by_merchant", (7,), max_rows=1)

    def test_read_profile_is_read_only_on_the_server(self):
        reg = self.registry()
        reg.register_read("db", "ro", self.read_only_sql, (), (("ro", type(self.read_only_value)),))
        self.assertEqual(reg.read("db", "ro"), ((self.read_only_value,),))

    def test_transaction_commit_and_rollback(self):
        reg = DatabaseRegistry(credentials(self.password))
        reg.add_profile(self.profile("rw", read_only=False))
        reg.register_write("rw", "add", "INSERT INTO ledger VALUES (%s,%s,%s,%s,%s,%s)",
                           (int, int, int, str, Decimal, date))
        reg.register_write("rw", "remove", "DELETE FROM ledger WHERE id=%s", (int,))
        reg.register_read("rw", "exists", "SELECT id FROM ledger WHERE id=%s", (int,), (("id", int),))
        with self.assertRaises(RuntimeError):
            with reg.transaction("rw") as tx:
                self.assertEqual(tx.execute("add", (90, 9, 1, "x", Decimal("0.10"), date(2026, 2, 1))), 1)
                raise RuntimeError("abort")
        self.assertEqual(reg.read("rw", "exists", (90,)), ())
        self.assertEqual(reg.execute("rw", "add", (91, 9, 1, "y", Decimal("0.20"), date(2026, 2, 2))), 1)
        self.assertEqual(reg.read("rw", "exists", (91,)), ((91,),))
        self.assertEqual(reg.execute("rw", "remove", (91,)), 1)

    def test_rejects_untrusted_certificate(self):
        reg = self.registry(ca=ENV["VANTA_LIVE_ROGUE_CA"])
        with self.assertRaisesRegex(DatabaseError, "^database connection failed$"):
            reg.read("db", "by_merchant", (7,))

    def test_rejects_hostname_mismatch(self):
        # The server certificate names only "localhost".
        reg = self.registry(host="127.0.0.1")
        with self.assertRaisesRegex(DatabaseError, "^database connection failed$"):
            reg.read("db", "by_merchant", (7,))

    def test_bad_password_error_is_sanitized(self):
        wrong = "wrong-" + self.password
        reg = self.registry(password=wrong)
        with self.assertRaises(DatabaseError) as caught:
            reg.read("db", "by_merchant", (7,))
        message = str(caught.exception)
        self.assertEqual(message, "database connection failed")
        self.assertNotIn(wrong, repr(caught.exception))

    def test_statement_timeout(self):
        reg = self.registry(statement_timeout=1)
        reg.register_read("db", "slow", self.sleep_sql, (), (("one", int),))
        started = time.monotonic()
        with self.assertRaises(DatabaseError):
            reg.read("db", "slow")
        self.assertLess(time.monotonic() - started, 2.5)


@skip_unless_live
class PostgreSQL(SQLVendor, unittest.TestCase):
    driver = "postgresql"
    port_env = "VANTA_LIVE_PG_PORT"
    sleep_sql = "SELECT 1 AS one FROM pg_sleep(3)"
    read_only_sql = "SELECT current_setting('transaction_read_only') AS ro"
    read_only_value = "on"

    @classmethod
    def connect_raw(cls):
        import psycopg
        return psycopg.connect(host="localhost", port=cls.port, dbname="vanta", user="vanta",
                               password=cls.password, sslmode="verify-full",
                               sslrootcert=ENV["VANTA_LIVE_CA"])

    def test_data_modifying_cte_is_refused_by_read_only_session(self):
        # The registry accepts a WITH statement as a read; the server's
        # read-only transaction must still refuse the DELETE inside it.
        reg = self.registry()
        reg.register_read("db", "sneaky",
                          "WITH gone AS (DELETE FROM ledger WHERE id=1 RETURNING id) SELECT id FROM gone",
                          (), (("id", int),))
        with self.assertRaises(DatabaseError):
            reg.read("db", "sneaky")
        reg.register_read("db", "one", "SELECT id FROM ledger WHERE id=1", (), (("id", int),))
        self.assertEqual(reg.read("db", "one"), ((1,),))


class MySQLFamily(SQLVendor):
    sleep_sql = "SELECT 1 AS one FROM (SELECT SLEEP(3)) AS pause"
    read_only_sql = "SELECT @@transaction_read_only AS ro"
    read_only_value = 1

    @classmethod
    def connect_raw(cls):
        import pymysql
        import ssl
        tls = ssl.create_default_context(cafile=ENV["VANTA_LIVE_CA"])
        return pymysql.connect(host="localhost", port=cls.port, user="vanta", password=cls.password,
                               database="vanta", ssl=tls)


@skip_unless_live
class MySQL(MySQLFamily, unittest.TestCase):
    driver = "mysql"
    port_env = "VANTA_LIVE_MYSQL_PORT"


@skip_unless_live
class MariaDB(MySQLFamily, unittest.TestCase):
    driver = "mariadb"
    port_env = "VANTA_LIVE_MARIADB_PORT"


@skip_unless_live
class MongoDB(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import pymongo
        from bson.int64 import Int64
        cls.port = int(ENV["VANTA_LIVE_MONGO_PORT"])
        cls.password = ENV["VANTA_LIVE_PASSWORD"]
        client = pymongo.MongoClient(host="localhost", port=cls.port, username="vanta",
                                     password=cls.password, authSource="vanta", tls=True,
                                     tlsCAFile=ENV["VANTA_LIVE_CA"], directConnection=True)
        try:
            people = client["vanta"]["people"]
            people.delete_many({})
            people.insert_many([{"email": "ada@example.test", "name": "Ada", "visits": Int64(2**40)},
                                {"email": "bob@example.test", "name": "Bob", "visits": 3}])
        finally:
            client.close()

    def registry(self, password=None, host="localhost", ca=None):
        reg = NoSQLRegistry(credentials(password or self.password))
        reg.add_profile(NoSQLProfile("docs", "mongodb", host, self.port, "live", "vanta",
                                     ca_file=ca or ENV["VANTA_LIVE_CA"]))
        reg.register_mongo_find_one("docs", "by_email", "people", "email", str,
                                    (("name", str), ("visits", int)))
        return reg

    def test_typed_find_one_and_int64(self):
        reg = self.registry()
        self.assertEqual(reg.mongo_find_one("docs", "by_email", "ada@example.test"), ("Ada", 2**40))
        self.assertIsNone(reg.mongo_find_one("docs", "by_email", "nobody@example.test"))

    def test_operator_injection_rejected(self):
        reg = self.registry()
        with self.assertRaises(DatabaseError):
            reg.mongo_find_one("docs", "by_email", {"$ne": ""})

    def test_rejects_untrusted_certificate_and_hostname(self):
        for reg in (self.registry(ca=ENV["VANTA_LIVE_ROGUE_CA"]), self.registry(host="127.0.0.1")):
            with self.assertRaisesRegex(DatabaseError, "^MongoDB read failed$|^NoSQL connection failed$"):
                reg.mongo_find_one("docs", "by_email", "ada@example.test")

    def test_bad_password_error_is_sanitized(self):
        wrong = "wrong-" + self.password
        with self.assertRaises(DatabaseError) as caught:
            self.registry(password=wrong).mongo_find_one("docs", "by_email", "ada@example.test")
        self.assertNotIn(wrong, repr(caught.exception))
        self.assertNotIn("Authentication", str(caught.exception))


@skip_unless_live
class Redis(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import redis
        cls.port = int(ENV["VANTA_LIVE_REDIS_PORT"])
        cls.password = ENV["VANTA_LIVE_PASSWORD"]
        client = redis.Redis(host="localhost", port=cls.port, username="vanta", password=cls.password,
                             ssl=True, ssl_ca_certs=ENV["VANTA_LIVE_CA"], ssl_cert_reqs="required")
        try:
            client.set("app:greeting", b"hello")
            client.set("app:big", b"x" * 2048)
        finally:
            client.close()

    def registry(self, password=None, host="localhost", ca=None):
        reg = NoSQLRegistry(credentials(password or self.password))
        reg.add_profile(NoSQLProfile("cache", "redis", host, self.port, "live", 0,
                                     ca_file=ca or ENV["VANTA_LIVE_CA"]))
        reg.register_redis_get("cache", "app", "app:", max_bytes=1024)
        return reg

    def test_prefixed_bounded_get(self):
        reg = self.registry()
        self.assertEqual(reg.redis_get("cache", "app", "greeting"), b"hello")
        self.assertEqual(reg.redis_get("cache", "app", "missing"), b"")
        with self.assertRaises(DatabaseError):
            reg.redis_get("cache", "app", "big")  # over max_bytes
        with self.assertRaises(DatabaseError):
            reg.redis_get("cache", "app", "../other key")

    def test_rejects_untrusted_certificate_and_hostname(self):
        for reg in (self.registry(ca=ENV["VANTA_LIVE_ROGUE_CA"]), self.registry(host="127.0.0.1")):
            with self.assertRaisesRegex(DatabaseError, "^Redis read failed$|^NoSQL connection failed$"):
                reg.redis_get("cache", "app", "greeting")

    def test_bad_password_error_is_sanitized(self):
        wrong = "wrong-" + self.password
        with self.assertRaises(DatabaseError) as caught:
            self.registry(password=wrong).redis_get("cache", "app", "greeting")
        self.assertNotIn(wrong, repr(caught.exception))


if __name__ == "__main__":
    unittest.main()
