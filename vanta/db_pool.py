"""Bounded read-only SQLite pooling for trusted synchronous hosts.

No raw SQL or connection lease is exposed to callers of registered operations.
The operator owns the database path, SQL registration and authorization. SQLite
is the only supported provider here; no remote credentials or guest I/O.
"""
from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import Condition, get_ident
import sqlite3
import time
from typing import Any

from .database import (
    ConnectionProfile, DatabaseError, DatabaseRegistry,
    MAX_BATCH, MAX_CELL, MAX_PAYLOAD, MAX_ROWS,
    _bounded_int, _call, _params, _read_authorizer, _valid_text, _value_size,
)


class PoolTimeout(DatabaseError):
    """A lease was not available before the configured acquisition deadline."""


@dataclass(frozen=True, slots=True)
class PoolStats:
    capacity: int
    allocated: int  # includes opening and borrowed slots
    idle: int
    waiting: int
    created: int
    discarded: int
    closed: bool


class SQLiteReadPool:
    """One sealed set of named operations, at most ``capacity`` connections.

    Bootstrap on the trusted host, then `seal()`. Callers supply only operation
    names and typed bind parameters, not database paths or SQL. Connections
    are opened lazily and borrowed exclusively. `stream()` is a same-thread
    context manager; exit it on early consumption, failure, or cancellation.
    Call `close()` during shutdown: it rejects new work, wakes waiting callers,
    closes idle connections, and closes borrowed ones when they are returned.
    Active calls are not forcibly interrupted by close.

    A passive pool wait and each lease have separate monotonic deadlines;
    progress handlers bound VM instructions and SQLite busy timeout bounds
    lock waits. OS filesystem stalls and caller scheduling remain outside these
    controls. No claim of hard preemption, RSS, or per-user authorization.
    """

    def __init__(self, database: str | Path, *, capacity: int = 4,
                 max_waiters: int = 32, wait_timeout: float = 2.0,
                 query_timeout: float = 5.0):
        _bounded_int(capacity, 1, 32, "pool capacity")
        _bounded_int(max_waiters, 0, 1024, "pool waiter limit")
        if type(wait_timeout) not in (int, float) or not .001 <= wait_timeout <= 60:
            raise DatabaseError("invalid pool wait timeout")
        if type(query_timeout) not in (int, float) or not .001 <= query_timeout <= 60:
            raise DatabaseError("invalid query timeout")
        if sqlite3.threadsafety != 3:
            raise DatabaseError("pool requires serialized SQLite build")
        if not isinstance(database, (str, Path)):
            raise DatabaseError("invalid trusted database path")
        if (not _valid_text(str(database), 4096) or not str(database) or
                str(database).startswith("file:") or str(database) == ":memory:"):
            raise DatabaseError("pool requires a regular SQLite database file")
        try:
            path = Path(database).resolve(strict=True)
            if not path.is_file():
                raise ValueError()
            self._uri = path.as_uri() + "?mode=ro"
        except (ValueError, OSError, RuntimeError):
            raise DatabaseError("pool requires a regular SQLite database file") from None
        self._registry = DatabaseRegistry()
        self._registry.add_profile(ConnectionProfile("pool", "sqlite", str(path)))
        self._capacity = capacity
        self._max_waiters = max_waiters
        self._wait_timeout = float(wait_timeout)
        self._query_timeout = float(query_timeout)
        self._cond = Condition()
        self._idle: list[sqlite3.Connection] = []
        self._allocated = self._waiting = self._created = self._discarded = 0
        self._sealed = self._closed = False

    def register_read(self, operation: str, sql: str, params: tuple[type, ...],
                      columns: tuple[tuple[str, type], ...]) -> None:
        """Trusted bootstrap only; same operation rules as DatabaseRegistry."""
        with self._cond:
            if self._sealed or self._closed:
                raise DatabaseError("database pool is sealed or closed")
            self._registry.register_read("pool", operation, sql, params, columns)

    def seal(self) -> None:
        with self._cond:
            if self._closed:
                raise DatabaseError("database pool is closed")
            self._registry.seal()
            self._sealed = True

    def stats(self) -> PoolStats:
        with self._cond:
            return PoolStats(self._capacity, self._allocated, len(self._idle),
                             self._waiting, self._created, self._discarded, self._closed)

    def __enter__(self) -> SQLiteReadPool:
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def _new(self, remaining: float) -> sqlite3.Connection:
        # Serialized SQLite, exclusive lease and no exposed connection object.
        conn = sqlite3.connect(self._uri, uri=True, isolation_level=None,
                               timeout=max(0.0, remaining), check_same_thread=False,
                               # Avoid retaining prepared statements containing
                               # previous request parameter bindings.
                               cached_statements=0)
        try:
            disable_extension = getattr(conn, "enable_load_extension", None)
            if disable_extension is not None:
                disable_extension(False)
            conn.execute("PRAGMA trusted_schema = OFF").close()
            conn.execute("PRAGMA foreign_keys = ON").close()
            conn.execute("PRAGMA query_only = ON").close()
            conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 8 * MAX_CELL)
            conn.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 64 * 1024)
            conn.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, 256)
            return conn
        except BaseException:
            conn.close()
            raise

    def _acquire(self) -> sqlite3.Connection:
        deadline = time.monotonic() + self._wait_timeout
        counted = False
        with self._cond:
            try:
                while True:
                    if self._closed or not self._sealed:
                        raise DatabaseError("database pool closed or not sealed")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise PoolTimeout("database pool acquisition deadline exceeded")
                    if self._idle:
                        return self._idle.pop()
                    if self._allocated < self._capacity:
                        self._allocated += 1  # reserve an opening slot under lock
                        break
                    if not counted:
                        if self._waiting >= self._max_waiters:
                            raise PoolTimeout("database pool waiter limit exceeded")
                        counted = True
                        self._waiting += 1
                    self._cond.wait(remaining)
            finally:
                if counted:
                    self._waiting -= 1
        # No pool lock while connecting. Reservation prevents oversubscription.
        try:
            conn = _call(self._new, deadline - time.monotonic(), failure="database pool connection failed")
        except BaseException:
            with self._cond:
                self._allocated -= 1
                self._cond.notify_all()
            raise
        with self._cond:
            self._created += 1
            closed = self._closed
            expired = time.monotonic() >= deadline
        if closed or expired:
            self._release(conn, False)
            if closed:
                raise DatabaseError("database pool is closed")
            raise PoolTimeout("database pool acquisition deadline exceeded")
        return conn

    def _release(self, conn: sqlite3.Connection, reusable: bool) -> None:
        # Cleanup before publishing an idle connection. No authorization,
        # progress handler, open cursor, or transaction may cross a lease.
        if reusable:
            try:
                conn.set_authorizer(None)
                conn.set_progress_handler(None, 0)
                conn.rollback()
                reusable = not conn.in_transaction
            except Exception:
                reusable = False
        with self._cond:
            if reusable and not self._closed:
                self._idle.append(conn)
                self._cond.notify_all()
                return
        # Retain the reservation until actual close, even on a bad lease.
        try:
            conn.close()
        except Exception:
            raise DatabaseError("database pool cleanup failed") from None
        finally:
            with self._cond:
                self._allocated -= 1
                self._discarded += 1
                self._cond.notify_all()

    def close(self) -> None:
        with self._cond:
            if self._closed:
                return
            self._closed = True
            idle, self._idle = self._idle, []
            self._cond.notify_all()
        # Every shutdown connection is retired, even if another close fails.
        failure = False
        for conn in idle:
            try:
                self._release(conn, False)
            except Exception:
                failure = True
        if failure:
            raise DatabaseError("database pool cleanup failed") from None

    @contextmanager
    def stream(self, operation: str, args: Sequence[Any] = (), *, batch_size: int = 128,
               max_rows: int = 100_000, max_bytes: int = 64 * 1024 * 1024
               ) -> Iterator[Iterator[tuple[tuple[Any, ...], ...]]]:
        """Yield an exclusively leased, bounded batch iterator inside a context.

        Later batch failure is possible after previously delivered results;
        consumers requiring all-or-nothing delivery should use `read()`.
        """
        _bounded_int(batch_size, 1, MAX_BATCH, "database batch size")
        _bounded_int(max_rows, 1, MAX_ROWS, "database row limit")
        _bounded_int(max_bytes, 1, MAX_PAYLOAD, "database payload limit")
        with self._cond:
            if self._closed or not self._sealed:
                raise DatabaseError("database pool closed or not sealed")
            op = self._registry._operation("pool", operation, False)
        bound = _params(op, args)
        conn = self._acquire()
        cursor = batches = None
        reusable = True
        deadline = time.monotonic() + self._query_timeout
        owner = get_ident()
        remaining_ops = 10_000_000

        def progress() -> int:
            nonlocal remaining_ops
            remaining_ops -= 1000
            return int(remaining_ops <= 0 or time.monotonic() >= deadline)

        def check_deadline() -> None:
            if time.monotonic() >= deadline:
                raise DatabaseError("database query deadline exceeded")

        try:
            conn.execute(f"PRAGMA busy_timeout = {int(self._query_timeout * 1000)}").close()
            conn.set_progress_handler(progress, 1000)
            conn.set_authorizer(_read_authorizer)
            cursor = conn.cursor()
            _call(cursor.execute, op.sql, bound, failure="database query failed")
            check_deadline()
            if cursor.description is None or tuple(c[0] for c in cursor.description) != tuple(n for n, _ in op.columns):
                raise DatabaseError("database result column mismatch")

            def iterate() -> Iterator[tuple[tuple[Any, ...], ...]]:
                nonlocal reusable
                rows_seen = payload_seen = 0
                result: list[tuple[Any, ...]] = []
                try:
                    while True:
                        if get_ident() != owner:
                            raise DatabaseError("database stream must stay on its owning thread")
                        check_deadline()
                        data = _call(cursor.fetchone, failure="database fetch failed")
                        check_deadline()
                        if data is None:
                            if result:
                                yield tuple(result)
                            return
                        if rows_seen >= max_rows:
                            raise DatabaseError("database row limit exceeded")
                        if len(data) != len(op.columns) or any(type(v) is not t for v, (_, t) in zip(data, op.columns)):
                            raise DatabaseError("database result type mismatch")
                        payload_seen += 16 + sum(_value_size(v) for v in data)
                        if payload_seen > max_bytes:
                            raise DatabaseError("database payload limit exceeded")
                        rows_seen += 1
                        result.append(tuple(data))
                        if len(result) == batch_size:
                            yield tuple(result)
                            result.clear()
                except GeneratorExit:
                    raise  # normal early close
                except BaseException:
                    reusable = False
                    raise

            batches = iterate()
            yield batches
        except sqlite3.Error:
            reusable = False
            raise DatabaseError("database query failed") from None
        except BaseException:
            reusable = False
            raise
        finally:
            try:
                if batches is not None:
                    batches.close()
                if cursor is not None:
                    cursor.close()
            except Exception:
                reusable = False
            try:
                self._release(conn, reusable)
            except Exception:
                raise DatabaseError("database pool cleanup failed") from None

    def read(self, operation: str, args: Sequence[Any] = (), *, max_rows: int = 1000,
             max_bytes: int = 16 * 1024 * 1024) -> tuple[tuple[Any, ...], ...]:
        with self.stream(operation, args, max_rows=max_rows, max_bytes=max_bytes) as batches:
            return tuple(row for batch in batches for row in batch)
