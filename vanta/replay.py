"""Trusted-host persistent nonce ledger; authenticate requests before consuming."""
from contextlib import contextmanager
import hashlib
import math
from pathlib import Path
import sqlite3
import time


class LedgerUnavailable(RuntimeError):
    """Capacity or storage failure; callers must reject the request."""


@contextmanager
def transaction(path):
    db = None
    try:
        db = sqlite3.connect(str(path), timeout=1.0, isolation_level=None)
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.execute("COMMIT")
    except sqlite3.Error:
        raise LedgerUnavailable("local durable storage unavailable") from None
    finally:
        if db is not None:
            db.close()


def _bounded_int(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"invalid {label}")
    return value


def _now(clock):
    value = clock()
    if type(value) not in (float, int) or not math.isfinite(value) or not 0 <= value <= 1e12:
        raise LedgerUnavailable("invalid host clock")
    return value


class ReplayLedger:
    """Atomic bounded replay detection in one operator-controlled SQLite file."""

    def __init__(self, path: Path, *, capacity=10000, clock=time.time):
        self._path = Path(path).absolute()
        self._capacity = _bounded_int(capacity, 1, 100000, "ledger capacity")
        self._clock = clock
        with transaction(self._path) as db:
            db.execute("CREATE TABLE IF NOT EXISTS replay_policy (id INTEGER PRIMARY KEY CHECK(id=1), capacity INTEGER NOT NULL)")
            db.execute("INSERT OR IGNORE INTO replay_policy VALUES(1,?)", (capacity,))
            if db.execute("SELECT capacity FROM replay_policy").fetchone() != (capacity,):
                raise ValueError("ledger policy mismatch")
            db.execute("CREATE TABLE IF NOT EXISTS replay_nonces (digest BLOB PRIMARY KEY, expires REAL NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS replay_expiry ON replay_nonces(expires)")

    def consume(self, scope: str, nonce: bytes, *, ttl: int) -> bool:
        """Return False on duplicate, raise on unavailable storage/full capacity."""
        if type(scope) is not str or not 1 <= len(scope) <= 128 or not scope.isascii() or not scope.isprintable():
            raise ValueError("invalid replay scope")
        if type(nonce) is not bytes or not 16 <= len(nonce) <= 128:
            raise ValueError("invalid nonce")
        _bounded_int(ttl, 1, 300, "replay TTL")
        digest = hashlib.sha256(b"VANTA-REPLAY-1\0" + len(scope).to_bytes(2, "big") + scope.encode("ascii") + nonce).digest()
        with transaction(self._path) as db:
            now = _now(self._clock)
            db.execute("DELETE FROM replay_nonces WHERE expires <= ?", (now,))
            if db.execute("SELECT 1 FROM replay_nonces WHERE digest=?", (digest,)).fetchone():
                return False
            if db.execute("SELECT count(*) FROM replay_nonces").fetchone()[0] >= self._capacity:
                raise LedgerUnavailable("replay ledger full")
            db.execute("INSERT INTO replay_nonces VALUES (?,?)", (digest, now + ttl))
            return True
