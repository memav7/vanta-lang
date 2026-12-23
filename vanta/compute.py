"""Vanta experimental compute, streaming, encryption, and database primitives.

Pure Python reference runtime, not an optimizing native backend. Callables and
registered SQL belong to trusted host code; never dispatch untrusted Python.
Budgets below limit element counts, not exact byte use of arbitrary Python objects.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import heapq
import json
import math
import queue
import secrets
import sqlite3
import struct
import threading
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

T = TypeVar('T')
R = TypeVar('R')

class ResourceLimit(ValueError):
    """Configured resource limit exceeded."""

class StreamIntegrityError(ValueError):
    """Malformed, incomplete, or unauthenticated stream."""

class CryptoUnavailable(RuntimeError):
    """The optional, established AEAD provider is not installed."""


def _positive(n: int, name: str) -> int:
    if type(n) is not int or n < 1:
        raise ValueError(f'{name} must be a positive integer')
    return n


def freeze(value: Any) -> Any:
    """Freeze supported recursively immutable values; reject opaque mutable values.

    Dictionaries with string keys become FrozenRecord; lists become tuples.
    Objects are not implicitly copied or serialized. Cycles/huge objects require
    an ingestion boundary and a resource limit before being passed here.
    """
    if type(value) in (type(None), bool, int, float, str, bytes):
        return value
    if type(value) is tuple:
        frozen = tuple(freeze(v) for v in value)
        return value if all(a is b for a, b in zip(frozen, value)) else frozen
    if type(value) is list:
        return tuple(freeze(v) for v in value)
    if type(value) is dict:
        return FrozenRecord(tuple((k, freeze(v)) for k, v in value.items()))
    if type(value) in (FrozenRecord, PersistentVector):
        return value
    raise TypeError(f'unsupported immutable value: {type(value).__name__}')


@dataclass(frozen=True, slots=True)
class FrozenRecord:
    """Compact immutable reference record (linear lookup; not a HAMT)."""
    fields: tuple[tuple[str, Any], ...] = ()

    def __post_init__(self) -> None:
        fields = tuple((k, freeze(v)) for k, v in self.fields)
        if any(type(k) is not str for k, _ in fields) or len({k for k, _ in fields}) != len(fields):
            raise ValueError('record keys must be unique strings')
        object.__setattr__(self, 'fields', fields)

    def __getitem__(self, key: str) -> Any:
        for name, value in self.fields:
            if name == key:
                return value
        raise KeyError(key)

    def with_field(self, key: str, value: Any) -> FrozenRecord:
        if type(key) is not str:
            raise TypeError('record key must be a string')
        frozen = freeze(value)
        if any(name == key for name, _ in self.fields):
            return FrozenRecord(tuple((name, frozen if name == key else previous) for name, previous in self.fields))
        return FrozenRecord(self.fields + ((key, frozen),))


@dataclass(frozen=True, slots=True, init=False)
class PersistentVector(Sequence[T]):
    """Chunked persistent vector, sharing unchanged tuples across versions.

    Lookup O(1); append/set copy one 32-item chunk and the O(n/32) spine.
    A full persistent trie is an intended future optimization.
    """
    _chunks: tuple[tuple[T, ...], ...]
    _size: int
    _CHUNK = 32

    def __init__(self) -> None:
        object.__setattr__(self, '_chunks', ())
        object.__setattr__(self, '_size', 0)

    @classmethod
    def _make(cls, chunks, size: int) -> PersistentVector:
        obj = cls()
        object.__setattr__(obj, '_chunks', chunks)
        object.__setattr__(obj, '_size', size)
        return obj

    @classmethod
    def from_iterable(cls, items: Iterable[T], max_items: int = 1_000_000) -> PersistentVector[T]:
        chunks = []
        chunk = []
        size = 0
        _positive(max_items, 'max_items')
        for item in items:
            if size >= max_items:
                raise ResourceLimit('vector item limit exceeded')
            chunk.append(freeze(item))
            size += 1
            if len(chunk) == cls._CHUNK:
                chunks.append(tuple(chunk))
                chunk.clear()
        if chunk:
            chunks.append(tuple(chunk))
        return cls._make(tuple(chunks), size)

    def __len__(self) -> int:
        return self._size

    def __getitem__(self, idx: int | slice):
        if isinstance(idx, slice):
            return tuple(self[i] for i in range(*idx.indices(self._size)))
        if idx < 0:
            idx += self._size
        if not 0 <= idx < self._size:
            raise IndexError(idx)
        return self._chunks[idx // self._CHUNK][idx % self._CHUNK]

    def __iter__(self) -> Iterator[T]:
        for chunk in self._chunks:
            yield from chunk

    def append(self, value: T) -> PersistentVector[T]:
        item = freeze(value)
        if not self._chunks or len(self._chunks[-1]) == self._CHUNK:
            chunks = self._chunks + ((item,),)
        else:
            chunks = self._chunks[:-1] + (self._chunks[-1] + (item,),)
        return self._make(chunks, self._size + 1)

    def set(self, index: int, value: T) -> PersistentVector[T]:
        if index < 0:
            index += self._size
        if not 0 <= index < self._size:
            raise IndexError(index)
        row, column = divmod(index, self._CHUNK)
        chunk = self._chunks[row]
        new_chunk = chunk[:column] + (freeze(value),) + chunk[column + 1:]
        return self._make(self._chunks[:row] + (new_chunk,) + self._chunks[row + 1:], self._size)


def parallel_map(fn: Callable[[T], R], items: Iterable[T], *, workers: int = 4,
                 max_pending: int = 8, mode: str = 'thread') -> Iterator[R]:
    """Ordered streaming map with a bounded number of in-flight futures.

    Use thread mode for I/O; process mode for CPU-bound Python functions (must
    be picklable). No automatic retry. On failure/cancellation pending tasks are
    cancelled when possible, running tasks must cooperate and terminate.
    """
    _positive(workers, 'workers')
    _positive(max_pending, 'max_pending')
    if workers > 64 or max_pending > 100_000:
        raise ResourceLimit('parallel worker/future limits exceeded')
    executors = {'thread': concurrent.futures.ThreadPoolExecutor,
                 'process': concurrent.futures.ProcessPoolExecutor}
    if mode not in executors:
        raise ValueError('mode must be thread or process')
    pool = executors[mode](max_workers=workers)
    pending: deque[concurrent.futures.Future] = deque()
    iterator = iter(items)
    exhausted = False
    try:
        while True:
            while not exhausted and len(pending) < max_pending:
                try:
                    value = next(iterator)
                except StopIteration:
                    exhausted = True
                    break
                pending.append(pool.submit(fn, value))
            if not pending:
                return
            yield pending.popleft().result()
    finally:
        for task in pending:
            task.cancel()
        pool.shutdown(wait=True, cancel_futures=True)


def sort_bounded(items: Iterable[T], *, key: Callable[[T], Any] | None = None,
                 reverse: bool = False, max_items: int = 100_000) -> tuple[T, ...]:
    """Stable adaptive sort (Python Timsort) with an enforced count limit."""
    _positive(max_items, 'max_items')
    bounded = []
    for item in items:
        if len(bounded) >= max_items:
            raise ResourceLimit('sorting item limit exceeded')
        bounded.append(item)
    bounded.sort(key=key, reverse=reverse)
    return tuple(bounded)


def binary_search(items: Sequence[T], target: Any, *, key: Callable[[T], Any] | None = None) -> int:
    """Leftmost exact match in ascending sorted input; -1 means absent."""
    transform = key if key is not None else lambda value: value
    low, high = 0, len(items)
    while low < high:
        mid = (low + high) // 2
        if transform(items[mid]) < target:
            low = mid + 1
        else:
            high = mid
    return low if low < len(items) and transform(items[low]) == target else -1


def top_k(items: Iterable[T], k: int, *, key: Callable[[T], Any] | None = None,
          largest: bool = True, max_k: int = 100_000) -> tuple[T, ...]:
    """Heap-based Top-K, O(k) auxiliary item storage; input consumption is streaming."""
    _positive(max_k, 'max_k')
    if type(k) is not int or not 0 <= k <= max_k:
        raise ResourceLimit('top-k count exceeds limit')
    if k == 0:
        return ()
    operation = heapq.nlargest if largest else heapq.nsmallest
    # Force iterator path so heapq cannot choose a full sort on a sized iterable.
    return tuple(operation(k, iter(items), key=key))


def batches(items: Iterable[T], size: int) -> Iterator[tuple[T, ...]]:
    """Pull-driven backpressure: hold only one count-bounded batch."""
    _positive(size, 'size')
    batch = []
    for item in items:
        batch.append(item)
        if len(batch) == size:
            yield tuple(batch)
            batch.clear()
    if batch:
        yield tuple(batch)


def buffered_stream(items: Iterable[T], *, capacity: int = 16) -> Iterator[T]:
    """Bounded producer/consumer stream with failure propagation and cancellation.

    There can be one additional source item in the producer. An arbitrary source
    blocked in next() cannot be forcibly killed; the daemon thread must be able
    to return cooperatively. Use pull-driven batches for untrusted iterables.
    """
    _positive(capacity, 'capacity')
    if capacity > 100_000:
        raise ResourceLimit('stream capacity exceeded')
    messages = queue.Queue(maxsize=capacity)
    stop = threading.Event()

    def send(kind: str, value: Any) -> bool:
        while not stop.is_set():
            try:
                messages.put((kind, value), timeout=.05)
                return True
            except queue.Full:
                pass
        return False

    def producer() -> None:
        try:
            for value in items:
                if not send('item', value):
                    return
        except BaseException as exc:
            send('error', exc)
        else:
            send('end', None)

    worker = threading.Thread(target=producer, name='vanta-stream-producer', daemon=True)
    worker.start()
    try:
        while True:
            kind, value = messages.get()
            if kind == 'end':
                return
            if kind == 'error':
                raise value
            yield value
    finally:
        stop.set()
        worker.join(timeout=.25)


def event_windows(items: Iterable[T], timestamp: Callable[[T], float], *,
                  seconds: float, max_items: int = 10_000) -> Iterator[tuple[float, tuple[T, ...]]]:
    """Bounded epoch-aligned tumbling windows on non-decreasing event time.

    Late/out-of-order events are rejected, not silently dropped. Empty windows
    are omitted. This is not a distributed watermark/checkpoint engine.
    """
    _positive(max_items, 'max_items')
    if not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or seconds <= 0:
        raise ValueError('window duration must be positive and finite')
    window = []
    bucket = None
    previous = -math.inf
    for item in items:
        when = timestamp(item)
        if not isinstance(when, (int, float)) or not math.isfinite(when) or when < previous:
            raise ValueError('event time must be finite and non-decreasing')
        key = math.floor(when / seconds)
        if bucket is not None and key != bucket:
            yield bucket * seconds, tuple(window)
            window.clear()
        bucket = key
        previous = when
        if len(window) >= max_items:
            raise ResourceLimit('event window item limit exceeded')
        window.append(item)
    if bucket is not None:
        yield bucket * seconds, tuple(window)


try:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
except ImportError:
    AESGCM = None  # no fallback: do not implement our own cryptography


class AEADStream:
    """Authenticated record stream using AES-256-GCM and HKDF-SHA256.

    Frames: fixed magic/random 256-bit stream ID; data frames; authenticated end.
    The header's stream ID derives an independent key, so a sequence counter
    can safely restart at zero for each newly generated random stream ID. Each
    stream has conservative total-byte/frame limits and must rotate at its cap. The
    API requires caller-managed master key bytes in trusted host code, not Vanta
    source. No raw key accessors or revealing repr. It does not handle KMS, wire
    transport length framing, or full-stream replay detection; use caller-managed
    unique context and durable replay protection if required. A consumer can
    receive authenticated records before the end check, so commit atomic results
    only after complete successful consumption.
    """
    _MAGIC = b'VANTA-AEAD1\x00'
    _SALT_SIZE = 32
    _MAX_RECORDS = 2**20 - 1  # rotate streams instead of approaching AES-GCM usage limits
    _MAX_TOTAL_BYTES = 1 << 30  # 1 GiB payload cap under each derived key

    def __init__(self, key: bytes, *, max_record_bytes: int = 1_048_576):
        if AESGCM is None:
            raise CryptoUnavailable('install the optional cryptography package')
        if type(key) is not bytes or len(key) != 32:
            raise ValueError('a 32-byte AES master key is required')
        _positive(max_record_bytes, 'max_record_bytes')
        if max_record_bytes > 16 * 1024 * 1024:
            raise ResourceLimit('record size exceeds 16 MiB cap')
        self.__key = key
        self._limit = max_record_bytes

    def __repr__(self):
        return '<AEADStream key=[REDACTED]>'

    def _derive(self, salt: bytes):
        key = HKDF(algorithm=hashes.SHA256(), length=32, salt=salt,
                   info=b'Vanta AEAD stream key v1').derive(self.__key)
        return AESGCM(key)

    def _context(self, context: bytes) -> bytes:
        if type(context) is not bytes or len(context) > 4096:
            raise ValueError('associated context must be bytes of at most 4096 bytes')
        return struct.pack('>I', len(context)) + context

    def _nonce_aad(self, header: bytes, seq: int, kind: bytes, context: bytes):
        nonce = seq.to_bytes(12, 'big')
        return nonce, header + nonce + kind + context

    def encrypt(self, records: Iterable[bytes], *, context: bytes = b'') -> Iterator[bytes]:
        associated = self._context(context)
        salt = secrets.token_bytes(self._SALT_SIZE)
        header = self._MAGIC + salt
        cipher = self._derive(salt)
        yield header
        seq = 0
        total = 0
        for record in records:
            if type(record) is not bytes:
                raise TypeError('stream records must be bytes')
            total += len(record)
            if len(record) > self._limit or seq >= self._MAX_RECORDS or total > self._MAX_TOTAL_BYTES:
                raise ResourceLimit('AEAD record size/count/total limit exceeded')
            kind = b'D'
            nonce, aad = self._nonce_aad(header, seq, kind, associated)
            yield kind + cipher.encrypt(nonce, record, aad)
            seq += 1
        kind = b'E'
        nonce, aad = self._nonce_aad(header, seq, kind, associated)
        yield kind + cipher.encrypt(nonce, b'', aad)

    def decrypt(self, frames: Iterable[bytes], *, context: bytes = b'') -> Iterator[bytes]:
        associated = self._context(context)
        iterator = iter(frames)
        header = next(iterator, None)
        if type(header) is not bytes or len(header) != len(self._MAGIC) + self._SALT_SIZE or not header.startswith(self._MAGIC):
            raise StreamIntegrityError('invalid or missing stream header')
        cipher = self._derive(header[len(self._MAGIC):])
        seq = 0
        total = 0
        for frame in iterator:
            if type(frame) is not bytes or not 17 <= len(frame) <= self._limit + 17:
                raise StreamIntegrityError('invalid frame size or type')
            kind = frame[:1]
            if kind not in (b'D', b'E') or (kind == b'D' and seq >= self._MAX_RECORDS):
                raise StreamIntegrityError('invalid frame kind or sequence')
            nonce, aad = self._nonce_aad(header, seq, kind, associated)
            try:
                record = cipher.decrypt(nonce, frame[1:], aad)
            except InvalidTag:
                raise StreamIntegrityError('stream authentication failed') from None
            if kind == b'E':
                if record or next(iterator, _END) is not _END:
                    raise StreamIntegrityError('invalid end or trailing frame')
                return
            total += len(record)
            if total > self._MAX_TOTAL_BYTES:
                raise ResourceLimit('AEAD total payload limit exceeded')
            yield record
            seq += 1
        raise StreamIntegrityError('missing authenticated stream end')


_END = object()


@dataclass(frozen=True, slots=True)
class _ReadSpec:
    sql: str
    params: tuple[type, ...]
    columns: tuple[tuple[str, type], ...]


@dataclass(frozen=True, slots=True)
class _WriteSpec:
    sql: str
    params: tuple[type, ...]


class SafeDatabase:
    """Reference SQLite adapter; only named, trusted-host registered SQL runs.

    The host creates tables via a migration before opening this adapter. SQL is
    not built from request data, arguments are bound, results have checked types.
    Single-thread-affine connection with one active operation and a read VM-step
    budget; no generic user-facing SQL, credentials, or
    remote connection logic. `execute_once` provides transactional idempotency
    only for a registered write and its journal in this same SQLite database.
    """
    _SQL_TYPES = (int, float, str, bytes, type(None))

    def __init__(self, path: str = ':memory:'):
        self._conn = sqlite3.connect(path, isolation_level=None, timeout=5)
        self._conn.execute('PRAGMA foreign_keys = ON')
        self._conn.execute('PRAGMA trusted_schema = OFF')
        self._conn.execute('CREATE TABLE IF NOT EXISTS _vanta_idempotency ('
                           'id TEXT PRIMARY KEY, fingerprint BLOB NOT NULL, '
                           'changed INTEGER NOT NULL)')
        self._reads: dict[str, _ReadSpec] = {}
        self._writes: dict[str, _WriteSpec] = {}
        self._busy = False

    def close(self):
        self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _valid_registration(self, name: str, sql: str, params: tuple[type, ...]):
        if type(name) is not str or not name.isidentifier() or name in self._reads or name in self._writes:
            raise ValueError('operation name must be a new valid identifier')
        if type(sql) is not str or any(t not in self._SQL_TYPES for t in params):
            raise TypeError('operation requires static SQL and known SQLite parameter types')

    def register_read(self, name: str, sql: str, params: tuple[type, ...], columns: tuple[tuple[str, type], ...]):
        self._valid_registration(name, sql, params)
        if not sql.lstrip().upper().startswith(('SELECT ', 'WITH ', 'SELECT\n', 'WITH\n')):
            raise ValueError('read registration must be SELECT or WITH query')
        if not columns or any(type(n) is not str or t not in self._SQL_TYPES for n, t in columns):
            raise ValueError('read requires valid result names and types')
        if len({n for n, _ in columns}) != len(columns):
            raise ValueError('result column names must be unique')
        self._reads[name] = _ReadSpec(sql, tuple(params), tuple(columns))

    def register_write(self, name: str, sql: str, params: tuple[type, ...]):
        self._valid_registration(name, sql, params)
        if not sql.lstrip().upper().startswith(('INSERT ', 'UPDATE ', 'DELETE ')):
            raise ValueError('write operation must be static INSERT, UPDATE or DELETE')
        self._writes[name] = _WriteSpec(sql, tuple(params))

    @staticmethod
    def _check_args(types: tuple[type, ...], args: Sequence[Any]) -> tuple[Any, ...]:
        values = tuple(args)
        if len(values) != len(types) or any(type(v) is not expected for v, expected in zip(values, types)):
            raise TypeError('operation parameter count or types do not match declared signature')
        return values

    @staticmethod
    def _read_authorizer(action, arg1, arg2, dbname, source):
        # SELECT and column reads, built-in functions, and recursive CTEs only.
        # load_extension is deliberately denied even though extension loading
        # is disabled by default on this adapter's SQLite connection.
        allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ,
                   sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}
        if action not in allowed or (action == sqlite3.SQLITE_FUNCTION and arg2 == 'load_extension'):
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    def read_stream(self, name: str, args: Sequence[Any] = (), *, batch_size: int = 128,
                    max_rows: int = 100_000, max_vm_steps: int = 5_000_000) -> Iterator[tuple[FrozenRecord, ...]]:
        _positive(batch_size, 'batch_size')
        _positive(max_rows, 'max_rows')
        _positive(max_vm_steps, 'max_vm_steps')
        if max_vm_steps < 1000:
            raise ValueError('max_vm_steps must be at least 1000')
        if batch_size > 10_000:
            raise ResourceLimit('database batch size exceeds limit')
        spec = self._reads[name]
        values = self._check_args(spec.params, args)
        if self._busy:
            raise RuntimeError('close the active database operation before starting another')
        self._busy = True
        remaining = max_vm_steps
        def progress():
            nonlocal remaining
            remaining -= 1000
            return remaining < 1000
        self._conn.set_authorizer(self._read_authorizer)
        self._conn.set_progress_handler(progress, 1000)
        cursor = None
        try:
            cursor = self._conn.execute(spec.sql, values)
            if tuple(c[0] for c in cursor.description or ()) != tuple(n for n, _ in spec.columns):
                raise TypeError('database result column names do not match declared schema')
            count = 0
            while True:
                rows = cursor.fetchmany(min(batch_size, max_rows - count + 1))
                if not rows:
                    return
                count += len(rows)
                if count > max_rows:
                    raise ResourceLimit('database row limit exceeded')
                output = []
                for row in rows:
                    if any(type(value) is not t for value, (_, t) in zip(row, spec.columns)):
                        raise TypeError('database result value does not match declared type')
                    output.append(FrozenRecord(tuple((name, value) for value, (name, _) in zip(row, spec.columns))))
                yield tuple(output)
        finally:
            if cursor is not None:
                cursor.close()
            self._conn.set_authorizer(None)
            self._conn.set_progress_handler(None, 0)
            self._busy = False

    def read(self, name: str, args: Sequence[Any] = (), *, max_rows: int = 1_000) -> tuple[FrozenRecord, ...]:
        return tuple(row for batch in self.read_stream(name, args, max_rows=max_rows) for row in batch)

    def execute_once(self, key: str, name: str, args: Sequence[Any] = ()) -> int:
        """Apply one registered write and journal result atomically in this DB.

        Reusing key with the same operation and arguments returns prior result;
        reusing key with different arguments fails. Does not synchronize any
        network/external side effects. Retention policy for journal is host-owned.
        """
        if type(key) is not str or not 1 <= len(key) <= 512:
            raise ValueError('idempotency key must contain 1–512 characters')
        spec = self._writes[name]
        values = self._check_args(spec.params, args)
        # Typed, unambiguous deterministic request identity. Never serialize SQL
        # by interpolating arguments; the fingerprint is not an auth credential.
        encoded = [[type(v).__name__, v.hex() if type(v) is bytes else v] for v in values]
        fingerprint = hashlib.sha256(json.dumps([name, spec.sql, encoded], separators=(',', ':'),
                                                allow_nan=False).encode()).digest()
        if self._busy:
            raise RuntimeError('close the active database operation before starting another')
        self._busy = True
        try:
            self._conn.execute('BEGIN IMMEDIATE')
            prior = self._conn.execute('SELECT fingerprint, changed FROM _vanta_idempotency WHERE id = ?', (key,)).fetchone()
            if prior is not None:
                if prior[0] != fingerprint:
                    raise ValueError('idempotency key reused with a different request')
                result = prior[1]
            else:
                cursor = self._conn.execute(spec.sql, values)
                if cursor.description is not None or cursor.rowcount < 0:
                    raise ValueError('registered operation must report changed row count')
                result = cursor.rowcount
                self._conn.execute('INSERT INTO _vanta_idempotency VALUES (?, ?, ?)', (key, fingerprint, result))
            self._conn.execute('COMMIT')
            return result
        except BaseException:
            if self._conn.in_transaction:
                self._conn.execute('ROLLBACK')
            raise
        finally:
            self._busy = False
