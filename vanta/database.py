"""Named database capabilities for trusted host bootstrap.

The source language should only receive explicitly registered profile/query
names and bound parameters. Connection details and credentials are supplied by
the trusted operator, never by application input. This is not a SQL parser,
sandbox, proxy, connection pool, or per-user authorization system. Deploy
least-privileged accounts, egress controls and backend workloads/timeouts.
Optional vendor drivers require installation and integration testing.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
import importlib
import importlib.util
import ipaddress
import math
from pathlib import Path
import re
import sqlite3
import ssl
import time
from typing import Any
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

MAX_ROWS = 1_000_000
MAX_BATCH = 4096
MAX_PAYLOAD = 128 * 1024 * 1024
MAX_CELL = 1024 * 1024
_SQL_TYPES = (int, float, bool, str, bytes, type(None), date, datetime, Decimal, UUID)
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,127}\Z")
_HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?\Z")
_DSN = re.compile(r"[A-Za-z0-9_.-]{1,128}\Z")
_DATABRICKS_PATH = re.compile(r"/sql/[A-Za-z0-9_./-]{1,500}\Z")


class DatabaseError(RuntimeError):
    """Sanitized capability failure; details from a vendor driver are hidden."""


@dataclass(frozen=True, slots=True)
class ConnectionProfile:
    """Trusted host configuration; a credential is a reference, not a value.

    SQLite/DuckDB database means a local path. SQL Server database is a trusted
    ODBC DSN. Oracle database is a service name; Databricks database is an
    approved warehouse HTTP path. A host may not be chosen by a source request.
    """
    name: str
    driver: str
    database: str
    host: str = ""
    port: int = 0
    credential: str | None = field(default=None, repr=False)
    read_only: bool = True
    connect_timeout: int = 5
    statement_timeout: int = 5
    ca_file: str | None = None


@dataclass(frozen=True, slots=True)
class DriverStatus:
    name: str
    module: str
    installed: bool
    parameter_style: str
    transactions: bool
    integration: str


@dataclass(frozen=True, slots=True)
class _Provider:
    module: str
    style: str
    factory: Callable[[ConnectionProfile, Mapping[str, str], bool], Any]
    cursor: Callable[[Any, bool], Any]
    transactions: bool
    local: bool = False
    credential_keys: tuple[str, ...] = ("user", "password")
    integration: str = "optional driver; live integration not verified"
    default_port: int = 0


@dataclass(frozen=True, slots=True)
class _Operation:
    sql: str = field(repr=False)
    params: tuple[type, ...] = ()
    columns: tuple[tuple[str, type], ...] = ()
    write: bool = False


def _name(value: Any) -> bool:
    return type(value) is str and _NAME.fullmatch(value) is not None


def _host(value: str) -> bool:
    if type(value) is not str or not value or len(value) > 253:
        return False
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return _HOST.fullmatch(value) is not None and ".." not in value


def _valid_text(value: Any, cap: int) -> bool:
    if type(value) is not str or len(value) > cap or "\x00" in value:
        return False
    try:
        return len(value.encode("utf-8")) <= cap
    except UnicodeError:
        return False


def _bounded_int(value: Any, lower: int, upper: int, label: str) -> None:
    if type(value) is not int or not lower <= value <= upper:
        raise DatabaseError("invalid " + label)


def _value_size(value: Any) -> int:
    """Conservative payload estimate; not Python object/driver heap accounting."""
    t = type(value)
    if t is str:
        if len(value) > MAX_CELL:
            raise DatabaseError("database text cell limit")
        try:
            n = len(value.encode("utf-8"))
        except UnicodeError:
            raise DatabaseError("invalid database text") from None
        if n > MAX_CELL:
            raise DatabaseError("database text cell limit")
        return n + 16
    if t is bytes:
        if len(value) > MAX_CELL:
            raise DatabaseError("database byte cell limit")
        return len(value) + 16
    if t is int:
        if not -(1 << 63) <= value < (1 << 63):
            raise DatabaseError("database integer exceeds signed 64-bit")
        return 16
    if t is float:
        if not math.isfinite(value):
            raise DatabaseError("non-finite database number")
        return 16
    if t is Decimal:
        v = value.as_tuple()
        if not value.is_finite() or len(v.digits) > 256 or abs(v.exponent) > 1024:
            raise DatabaseError("database decimal limit")
        return len(v.digits) + 32
    if t in (bool, type(None), date, datetime, UUID):
        return 32
    raise DatabaseError("unsupported database scalar type")


def _params(op: _Operation, args: Sequence[Any]) -> tuple[Any, ...]:
    if type(args) not in (tuple, list) or len(args) != len(op.params):
        raise DatabaseError("database parameter count mismatch")
    out = tuple(args)
    if any(type(v) is not t for v, t in zip(out, op.params)):
        raise DatabaseError("database parameter type mismatch")
    if sum(_value_size(v) for v in out) > 8 * 1024 * 1024:
        raise DatabaseError("database parameter payload limit")
    return out


def _call(fn: Callable[..., Any], *args: Any, failure: str = "database operation failed") -> Any:
    """Never pass a driver exception string (which can contain DSNs/passwords)."""
    try:
        return fn(*args)
    except Exception:
        raise DatabaseError(failure) from None


def _quiet(fn: Callable[[], Any]) -> None:
    try:
        fn()
    except Exception:
        pass


def _default_cursor(conn: Any, read: bool) -> Any:
    return conn.cursor()


def _sqlite(p: ConnectionProfile, _secret: Mapping[str, str], writable: bool) -> sqlite3.Connection:
    if p.database == ":memory:":
        conn = sqlite3.connect(":memory:", isolation_level=None, timeout=p.connect_timeout)
    else:
        # A path comes from trusted bootstrap, converted to an escaped URI.
        # Neither the language nor a user request supplies SQLite URI options.
        uri = Path(p.database).resolve().as_uri() + ("?mode=rw" if writable else "?mode=ro")
        conn = sqlite3.connect(uri, uri=True, isolation_level=None, timeout=p.connect_timeout)
    try:
        # Some Python builds (notably macOS) omit loadable extension support.
        # In that case the disabling API does not exist; no extension can be
        # enabled through it. The SQL authorizers also deny load_extension.
        disable_extension = getattr(conn, "enable_load_extension", None)
        if disable_extension is not None:
            disable_extension(False)
        conn.execute("PRAGMA trusted_schema = OFF")
        conn.execute("PRAGMA foreign_keys = ON")
        if not writable:
            conn.execute("PRAGMA query_only = ON")
        if hasattr(conn, "setlimit"):
            conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 8 * MAX_CELL)
            conn.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 64 * 1024)
            conn.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, 256)
        remaining = 10_000_000
        end = time.monotonic() + p.statement_timeout

        def progress() -> int:
            nonlocal remaining
            remaining -= 1000
            return int(remaining <= 0 or time.monotonic() >= end)

        conn.set_progress_handler(progress, 1000)
        return conn
    except BaseException:
        _quiet(conn.close)
        raise


def _read_authorizer(action: int, arg1: str | None, arg2: str | None, *_: Any) -> int:
    allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
               sqlite3.SQLITE_RECURSIVE}
    if action not in allowed or (action == sqlite3.SQLITE_FUNCTION and
                                 (arg2 or arg1 or "").lower() == "load_extension"):
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def _write_authorizer(action: int, arg1: str | None, arg2: str | None,
                      database: str | None, source: str | None) -> int:
    """Permit registered DML, but not schema/attachment/transaction control."""
    if action in (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE):
        if database != "main" or (arg1 or "").lower().startswith("sqlite_"):
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    return _read_authorizer(action, arg1, arg2, database, source)


def _postgres(p: ConnectionProfile, secret: Mapping[str,str], writable: bool) -> Any:
    m = importlib.import_module("psycopg")
    opts: dict[str, Any] = dict(host=p.host, port=p.port or 5432, dbname=p.database,
                               user=secret["user"], password=secret["password"],
                               connect_timeout=p.connect_timeout, sslmode="verify-full",
                               options=f"-c statement_timeout={p.statement_timeout * 1000}")
    if p.ca_file:
        opts["sslrootcert"] = p.ca_file
    conn = m.connect(**opts)
    try:
        conn.read_only = not writable
        return conn
    except BaseException:
        _quiet(conn.close)
        raise


def _postgres_cursor(conn: Any, read: bool) -> Any:
    # Server-side cursor rather than an eagerly materialized client cursor.
    return conn.cursor(name="vanta_stream") if read else conn.cursor()


def _mysql(p: ConnectionProfile, secret: Mapping[str,str], writable: bool) -> Any:
    m = importlib.import_module("pymysql")
    tls = ssl.create_default_context(cafile=p.ca_file)
    tls.check_hostname = True
    tls.verify_mode = ssl.CERT_REQUIRED
    # Pass only the verifying context. PyMySQL's ssl_verify_cert and
    # ssl_verify_identity arguments replace a supplied context with one built
    # from ssl_ca, which would silently drop the profile's CA file.
    conn = m.connect(host=p.host, port=p.port or (9030 if p.driver == "starrocks" else 3306),
                     database=p.database, user=secret["user"], password=secret["password"],
                     connect_timeout=p.connect_timeout, read_timeout=p.statement_timeout,
                     write_timeout=p.statement_timeout, autocommit=False, ssl=tls)
    try:
        # StarRocks has a SQL dialect of its own; read-only deployment role is
        # required there, not an unverified MySQL transaction-mode statement.
        if not writable and p.driver != "starrocks":
            c = conn.cursor()
            try:
                c.execute("SET SESSION TRANSACTION READ ONLY")
            finally:
                c.close()
        return conn
    except BaseException:
        _quiet(conn.close)
        raise


def _mysql_cursor(conn: Any, read: bool) -> Any:
    return conn.cursor(importlib.import_module("pymysql.cursors").SSCursor) if read else conn.cursor()


def _clickhouse(p: ConnectionProfile, secret: Mapping[str,str], writable: bool) -> Any:
    if writable:
        raise DatabaseError("ClickHouse read-only capability")
    m = importlib.import_module("clickhouse_driver.dbapi")
    opts: dict[str, Any] = dict(host=p.host, port=p.port or 9440, database=p.database,
                              user=secret["user"], password=secret["password"],
                              secure=True, verify=True, connect_timeout=p.connect_timeout,
                              send_receive_timeout=p.statement_timeout,
                              settings={"readonly": 1, "max_execution_time": p.statement_timeout})
    if p.ca_file:
        opts["ca_certs"] = p.ca_file
    return m.connect(**opts)


def _duckdb(p: ConnectionProfile, _secret: Mapping[str,str], writable: bool) -> Any:
    m = importlib.import_module("duckdb")
    # No automatic external scans/extensions. Build/migrate the local database
    # with trusted tooling before opening a capability.
    return m.connect(database=p.database, read_only=not writable and p.database != ":memory:",
                     config={"enable_external_access": "false",
                             "autoinstall_known_extensions": "false",
                             "autoload_known_extensions": "false"})


def _brace(value: str) -> str:
    # ODBC values may contain delimiters; quote as one value, including }.
    return "{" + value.replace("}", "}}") + "}"


def _sqlserver(p: ConnectionProfile, secret: Mapping[str,str], writable: bool) -> Any:
    # DSN must refer to an operator-installed Microsoft SQL Server ODBC driver
    # that supports Encrypt / TrustServerCertificate. No arbitrary DSN strings.
    m = importlib.import_module("pyodbc")
    connection = ("DSN=" + _brace(p.database) + ";UID=" + _brace(secret["user"]) +
                  ";PWD=" + _brace(secret["password"]) +
                  ";Encrypt=yes;TrustServerCertificate=no;")
    conn = m.connect(connection, timeout=p.connect_timeout, autocommit=False)
    try:
        conn.timeout = p.statement_timeout
        return conn
    except BaseException:
        _quiet(conn.close)
        raise


def _oracle(p: ConnectionProfile, secret: Mapping[str,str], writable: bool) -> Any:
    m = importlib.import_module("oracledb")
    params = m.ConnectParams(host=p.host, port=p.port or 2484, service_name=p.database,
                             protocol="tcps", ssl_server_dn_match=True,
                             tcp_connect_timeout=p.connect_timeout)
    conn = m.connect(user=secret["user"], password=secret["password"], params=params)
    try:
        conn.call_timeout = p.statement_timeout * 1000
        if not writable:
            c = conn.cursor()
            try:
                c.execute("SET TRANSACTION READ ONLY")
            finally:
                c.close()
        return conn
    except BaseException:
        _quiet(conn.close)
        raise


def _databricks(p: ConnectionProfile, secret: Mapping[str,str], writable: bool) -> Any:
    if writable:
        raise DatabaseError("Databricks read-only capability")
    # Connector TLS defaults, trusted warehouse host/path and read-only
    # principal. No undocumented/private timeout or insecure TLS override.
    m = importlib.import_module("databricks.sql")
    return m.connect(server_hostname=p.host, http_path=p.database, access_token=secret["token"])


def _providers() -> dict[str, _Provider]:
    live = "live TLS integration tested (tests/test_live_databases.py)"
    postgres = _Provider("psycopg", "format", _postgres, _postgres_cursor, True,
                         integration=live, default_port=5432)
    mysql = _Provider("pymysql", "format", _mysql, _mysql_cursor, True,
                      integration=live, default_port=3306)
    return {
        "sqlite": _Provider("sqlite3", "qmark", _sqlite, _default_cursor, True, True, (),
                            "verified local SQLite integration"),
        "postgresql": postgres,
        "postgres": postgres,
        "mysql": mysql,
        "mariadb": mysql,
        "starrocks": _Provider("pymysql", "format", _mysql, _mysql_cursor, False, default_port=9030),
        "clickhouse": _Provider("clickhouse_driver.dbapi", "driver-native", _clickhouse, _default_cursor,
                                False, default_port=9440),
        "duckdb": _Provider("duckdb", "qmark", _duckdb, _default_cursor, False, True, ()),
        "sqlserver": _Provider("pyodbc", "qmark", _sqlserver, _default_cursor, True),
        "oracle": _Provider("oracledb", "numeric", _oracle, _default_cursor, True, default_port=2484),
        "databricks": _Provider("databricks.sql", "qmark", _databricks, _default_cursor, False,
                                credential_keys=("token",)),
    }


class DatabaseRegistry:
    """Trusted capability registry and bounded DB-API reads/writes.

    Use one registry per service's authorized connection/operation set. Query
    names, not SQL, should be exposed to application requests. The registry
    intentionally opens a fresh connection per operation/transaction; generic
    pooling and retrying writes are not implemented. Drivers may buffer rows
    internally; the bounds here constrain delivery, not driver/server RSS.
    """
    def __init__(self, credential_resolver: Callable[[str], Mapping[str,str]] | None = None):
        if credential_resolver is not None and not callable(credential_resolver):
            raise DatabaseError("invalid credential resolver")
        self._resolver = credential_resolver
        self._providers = _providers()
        self._profiles: dict[str, ConnectionProfile] = {}
        self._ops: dict[tuple[str, str], _Operation] = {}
        self._sealed = False

    def seal(self) -> None:
        """Close capability registration after trusted, single-threaded bootstrap."""
        self._sealed = True

    def _require_unsealed(self) -> None:
        if self._sealed:
            raise DatabaseError("database registry is sealed")

    def driver_status(self) -> tuple[DriverStatus, ...]:
        out = []
        for name, provider in sorted(self._providers.items()):
            try:
                installed = provider.module == "(host)" or importlib.util.find_spec(provider.module) is not None
            except (ImportError, ModuleNotFoundError, ValueError):
                installed = False
            out.append(DriverStatus(name, provider.module, installed, provider.style,
                                    provider.transactions, provider.integration))
        return tuple(out)

    def register_driver(self, name: str,
                        factory: Callable[[ConnectionProfile, Mapping[str,str], bool], Any],
                        *, paramstyle: str = "driver-native", transactions: bool = False,
                        cursor_factory: Callable[[Any, bool], Any] = _default_cursor,
                        credential_keys: tuple[str, ...] = ("user", "password")) -> None:
        """Trusted extension for a DB-API compatible provider (e.g. ODBC).

        Factory must supply authenticated endpoint/TLS, least privilege,
        transaction behavior and safe cursor semantics. This is an extension
        point, not built-in support for non-SQL systems such as MongoDB/Redis.
        """
        self._require_unsealed()
        if not _name(name) or name in self._providers or not callable(factory) or not callable(cursor_factory):
            raise DatabaseError("invalid or duplicate driver")
        if paramstyle not in ("qmark", "format", "numeric", "named", "pyformat", "driver-native"):
            raise DatabaseError("invalid parameter style")
        if type(transactions) is not bool or type(credential_keys) is not tuple or len(credential_keys) > 8 or (
                len(set(credential_keys)) != len(credential_keys) or any(not _name(k) for k in credential_keys)):
            raise DatabaseError("invalid provider policy")
        self._providers[name] = _Provider("(host)", paramstyle, factory, cursor_factory,
                                          transactions, credential_keys=credential_keys,
                                          integration="trusted external adapter; host must verify")

    def add_profile(self, p: ConnectionProfile) -> None:
        self._require_unsealed()
        if type(p) is not ConnectionProfile or not _name(p.name) or p.name in self._profiles:
            raise DatabaseError("invalid or duplicate database profile")
        if type(p.driver) is not str or p.driver not in self._providers:
            raise DatabaseError("unknown database driver")
        provider = self._providers[p.driver]
        if not _valid_text(p.database, 4096) or not p.database:
            raise DatabaseError("invalid trusted database configuration")
        _bounded_int(p.port, 0, 65535, "database port")
        _bounded_int(p.connect_timeout, 1, 60, "connection timeout")
        _bounded_int(p.statement_timeout, 1, 300, "statement timeout")
        if type(p.read_only) is not bool or (not p.read_only and not provider.transactions):
            raise DatabaseError("driver/profile does not support writes")
        if p.ca_file is not None and not _valid_text(p.ca_file, 4096):
            raise DatabaseError("invalid CA configuration")
        if provider.local:
            if p.host or p.port or p.credential is not None or p.ca_file is not None or p.database.startswith("file:"):
                raise DatabaseError("local database profile cannot use network or secret options")
        elif p.driver == "sqlserver":
            if not _DSN.fullmatch(p.database) or p.host or p.port or p.ca_file is not None:
                raise DatabaseError("SQL Server requires trusted ODBC DSN")
        elif p.driver == "databricks":
            if not _host(p.host) or not _DATABRICKS_PATH.fullmatch(p.database) or not p.read_only or p.port or p.ca_file is not None:
                raise DatabaseError("invalid trusted Databricks configuration")
        else:
            if not _host(p.host):
                raise DatabaseError("trusted database host required")
            if p.driver == "oracle" and p.ca_file is not None:
                raise DatabaseError("Oracle TCPS trust configuration is host-owned")
        if provider.credential_keys:
            if not _name(p.credential) or self._resolver is None:
                raise DatabaseError("credential reference and resolver required")
        elif p.credential is not None:
            raise DatabaseError("profile does not use credential reference")
        self._profiles[p.name] = p

    def _profile(self, name: str) -> tuple[ConnectionProfile, _Provider]:
        if type(name) is not str or name not in self._profiles:
            raise DatabaseError("unknown database profile")
        p = self._profiles[name]
        return p, self._providers[p.driver]

    def _register(self, profile: str, operation: str, sql: str, params: tuple[type, ...],
                  columns: tuple[tuple[str, type], ...], write: bool) -> None:
        self._require_unsealed()
        p, provider = self._profile(profile)
        if not _name(operation) or (profile, operation) in self._ops:
            raise DatabaseError("invalid or duplicate query operation")
        if not _valid_text(sql, 64 * 1024) or ";" in sql:
            raise DatabaseError("one registered SQL statement required; omit semicolon")
        first = sql.lstrip().split(None, 1)[0].upper() if sql.strip() else ""
        if write:
            if p.read_only or not provider.transactions or first not in ("INSERT", "UPDATE", "DELETE"):
                raise DatabaseError("operation is not permitted for writes")
        elif first not in ("SELECT", "WITH"):
            raise DatabaseError("registered read requires SELECT or WITH")
        if type(params) is not tuple or len(params) > 128 or any(t not in _SQL_TYPES for t in params):
            raise DatabaseError("invalid parameter schema")
        if not write:
            if type(columns) is not tuple or not 1 <= len(columns) <= 128:
                raise DatabaseError("invalid result schema")
            names: list[str] = []
            for col in columns:
                if type(col) is not tuple or len(col) != 2 or not _name(col[0]) or col[1] not in _SQL_TYPES:
                    raise DatabaseError("invalid result column schema")
                names.append(col[0])
            if len(set(names)) != len(names):
                raise DatabaseError("duplicate result column")
        self._ops[(profile, operation)] = _Operation(sql, params, columns, write)

    def register_read(self, profile: str, operation: str, sql: str, params: tuple[type, ...],
                      columns: tuple[tuple[str, type], ...]) -> None:
        self._register(profile, operation, sql, params, columns, False)

    def register_write(self, profile: str, operation: str, sql: str,
                       params: tuple[type, ...]) -> None:
        self._register(profile, operation, sql, params, (), True)

    def _operation(self, profile: str, operation: str, write: bool) -> _Operation:
        if type(profile) is not str or type(operation) is not str:
            raise DatabaseError("invalid query operation")
        op = self._ops.get((profile, operation))
        if op is None or op.write != write:
            raise DatabaseError("unknown or unauthorized query operation")
        return op

    def _connect(self, profile: str, writable: bool) -> tuple[ConnectionProfile, _Provider, Any]:
        p, provider = self._profile(profile)
        if writable and (p.read_only or not provider.transactions):
            raise DatabaseError("writes are not permitted")
        if provider.module != "(host)":
            try:
                if importlib.util.find_spec(provider.module) is None:
                    raise ImportError()
            except (ImportError, ModuleNotFoundError, ValueError):
                raise DatabaseError("optional database driver unavailable") from None
        secret: dict[str, str] = {}
        if provider.credential_keys:
            raw = _call(self._resolver, p.credential, failure="database credentials unavailable")
            if not isinstance(raw, Mapping) or set(raw) != set(provider.credential_keys) or any(
                    not _valid_text(raw[k], 4096) or not raw[k] for k in provider.credential_keys):
                raise DatabaseError("invalid resolved credentials")
            secret = dict(raw)
        try:
            conn = _call(provider.factory, p, secret, writable, failure="database connection failed")
        finally:
            secret.clear()  # avoid retaining a registry copy; Python cannot zeroize driver allocations
        return p, provider, conn

    def read_stream(self, profile: str, operation: str, args: Sequence[Any] = (), *,
                    batch_size: int = 128, max_rows: int = 100_000,
                    max_bytes: int = 64 * 1024 * 1024) -> Iterator[tuple[tuple[Any, ...], ...]]:
        """Yield immutable bounded batches. Close iterator if consumption stops.

        A later bound/schema failure can occur after earlier batches were
        yielded. This is streaming, not an all-or-nothing result.
        """
        _bounded_int(batch_size, 1, MAX_BATCH, "database batch size")
        _bounded_int(max_rows, 1, MAX_ROWS, "database row limit")
        _bounded_int(max_bytes, 1, MAX_PAYLOAD, "database payload limit")
        op = self._operation(profile, operation, False)
        bound = _params(op, args)
        p, provider, conn = self._connect(profile, False)
        cursor = None
        try:
            if p.driver == "sqlite":
                conn.set_authorizer(_read_authorizer)
            end = time.monotonic() + p.statement_timeout
            cursor = _call(provider.cursor, conn, True, failure="database cursor failed")
            _call(cursor.execute, op.sql, bound, failure="database query failed")
            info = _call(lambda: cursor.description, failure="database result metadata failed")
            if info is None or _call(lambda: tuple(c[0] for c in info)) != tuple(n for n, _ in op.columns):
                raise DatabaseError("database result column mismatch")
            rows_seen = 0
            payload_seen = 0
            result: list[tuple[Any, ...]] = []
            # Validate each fetched row before collecting it into an output
            # batch. An oversized malformed row cannot trigger batch_size
            # simultaneous oversized Python values. Vendor cursor prefetch
            # and buffering are still outside this adapter’s accounting.
            while True:
                if time.monotonic() >= end:
                    raise DatabaseError("database query deadline exceeded")
                rows = _call(cursor.fetchmany, 1, failure="database fetch failed")
                if time.monotonic() >= end:
                    raise DatabaseError("database query deadline exceeded")
                if not rows:
                    if result:
                        yield tuple(result)
                    return
                if len(rows) != 1 or rows_seen >= max_rows:
                    raise DatabaseError("database row limit exceeded")
                data = _call(tuple, rows[0])
                if len(data) != len(op.columns) or any(type(v) is not t for v, (_, t) in zip(data, op.columns)):
                    raise DatabaseError("database result type mismatch")
                payload_seen += 16 + sum(_value_size(v) for v in data)
                if payload_seen > max_bytes:
                    raise DatabaseError("database payload limit exceeded")
                rows_seen += 1
                result.append(data)
                if len(result) == batch_size:
                    yield tuple(result)
                    result.clear()
        finally:
            if cursor is not None:
                _quiet(cursor.close)
            if p.driver == "sqlite":
                _quiet(lambda: conn.set_authorizer(None))
                _quiet(lambda: conn.set_progress_handler(None, 0))
            if provider.transactions:
                _quiet(conn.rollback)
            _quiet(conn.close)

    def read(self, profile: str, operation: str, args: Sequence[Any] = (), *,
             max_rows: int = 1_000, max_bytes: int = 16 * 1024 * 1024) -> tuple[tuple[Any, ...], ...]:
        return tuple(row for batch in self.read_stream(profile, operation, args,
                                                        max_rows=max_rows, max_bytes=max_bytes) for row in batch)

    @contextmanager
    def transaction(self, profile: str) -> Iterator["_Transaction"]:
        """Only explicitly transactional providers and writable profiles."""
        p, provider, conn = self._connect(profile, True)
        tx = _Transaction(self, p, provider, conn)
        try:
            if p.driver == "sqlite":
                _call(conn.execute, "BEGIN IMMEDIATE", failure="database transaction begin failed")
            elif p.driver == "duckdb":
                _call(conn.execute, "BEGIN TRANSACTION", failure="database transaction begin failed")
            yield tx
            if tx._failed:
                raise DatabaseError("transaction failed and cannot commit")
            tx._check_deadline()
            _call(conn.commit, failure="database commit failed")
        except BaseException:
            _quiet(conn.rollback)
            raise
        finally:
            tx._active = False
            _quiet(conn.close)

    def execute(self, profile: str, operation: str, args: Sequence[Any] = ()) -> int:
        with self.transaction(profile) as tx:
            return tx.execute(operation, args)


class _Transaction:
    def __init__(self, registry: DatabaseRegistry, profile: ConnectionProfile,
                 provider: _Provider, connection: Any):
        self._registry = registry
        self._profile = profile
        self._provider = provider
        self._conn = connection
        self._failed = False
        self._active = True
        self._deadline = time.monotonic() + profile.statement_timeout

    def _check_deadline(self) -> None:
        if time.monotonic() >= self._deadline:
            self._failed = True
            raise DatabaseError("database transaction deadline exceeded")

    def execute(self, operation: str, args: Sequence[Any] = ()) -> int:
        if not self._active or self._failed:
            raise DatabaseError("transaction is inactive or failed")
        cursor = None
        try:
            self._check_deadline()
            op = self._registry._operation(self._profile.name, operation, True)
            bound = _params(op, args)
            if self._profile.driver == "sqlite":
                self._conn.set_authorizer(_write_authorizer)
            cursor = _call(self._provider.cursor, self._conn, False)
            _call(cursor.execute, op.sql, bound, failure="database write failed")
            self._check_deadline()
            count = _call(lambda: cursor.rowcount)
            if _call(lambda: cursor.description) is not None or type(count) is not int or count < 0:
                raise DatabaseError("database write must report a changed row count")
            return count
        except BaseException:
            self._failed = True
            raise
        finally:
            if cursor is not None:
                _quiet(cursor.close)
            if self._profile.driver == "sqlite":
                _quiet(lambda: self._conn.set_authorizer(None))
