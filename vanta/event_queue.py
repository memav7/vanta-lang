"""Bounded local durable at-least-once queue for trusted host workers."""
from dataclasses import dataclass
from pathlib import Path
import secrets
import time
from .replay import LedgerUnavailable, transaction, _now, _bounded_int


class QueueFull(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class Lease:
    event_id: str
    payload: bytes
    attempt: int
    token: str
    expires: float


class EventQueue:
    def __init__(self, path: Path, *, capacity=1000, max_payload=65536,
                 max_attempts=3, clock=time.time):
        self._path = Path(path).absolute()
        self._capacity = _bounded_int(capacity, 1, 100000, "queue capacity")
        self._max_payload = _bounded_int(max_payload, 1, 1048576, "payload limit")
        self._max_attempts = _bounded_int(max_attempts, 1, 100, "attempt limit")
        # Keep total admitted payload bounded independently of per-item limit.
        if capacity * max_payload > 256 * 1024 * 1024:
            raise ValueError("queue payload budget exceeds 256 MiB")
        self._clock = clock
        with transaction(self._path) as db:
            db.execute("CREATE TABLE IF NOT EXISTS queue_policy (id INTEGER PRIMARY KEY CHECK(id=1), capacity INTEGER, payload INTEGER, attempts INTEGER)")
            policy = (capacity, max_payload, max_attempts)
            db.execute("INSERT OR IGNORE INTO queue_policy VALUES(1,?,?,?)", policy)
            if db.execute("SELECT capacity,payload,attempts FROM queue_policy").fetchone() != policy:
                raise ValueError("queue policy mismatch")
            db.execute("""CREATE TABLE IF NOT EXISTS event_jobs (
                seq INTEGER PRIMARY KEY, event_id TEXT NOT NULL UNIQUE,
                payload BLOB NOT NULL, state TEXT NOT NULL,
                attempt INTEGER NOT NULL DEFAULT 0, token TEXT, expires REAL)""")
            db.execute("CREATE INDEX IF NOT EXISTS event_state ON event_jobs(state, seq)")

    @staticmethod
    def _validate_id(event_id):
        if (type(event_id) is not str or not 1 <= len(event_id) <= 128
                or not event_id.isascii() or not event_id.isprintable()):
            raise ValueError("invalid event ID")

    def put(self, event_id: str, payload: bytes) -> bool:
        self._validate_id(event_id)
        if type(payload) is not bytes or len(payload) > self._max_payload:
            raise ValueError("invalid payload")
        with transaction(self._path) as db:
            row = db.execute("SELECT payload FROM event_jobs WHERE event_id=?", (event_id,)).fetchone()
            if row is not None:
                if row[0] != payload:
                    raise ValueError("event ID already used for different payload")
                return False
            if db.execute("SELECT count(*) FROM event_jobs").fetchone()[0] >= self._capacity:
                raise QueueFull("queue capacity reached")
            db.execute("INSERT INTO event_jobs(event_id,payload,state) VALUES(?,?,'pending')", (event_id,payload))
            return True

    def claim(self, *, lease_seconds=30) -> Lease | None:
        _bounded_int(lease_seconds, 1, 300, "lease interval")
        with transaction(self._path) as db:
            now = _now(self._clock)
            db.execute("""UPDATE event_jobs SET state='dead',token=NULL,expires=NULL
                WHERE state='leased' AND expires<=? AND attempt>=?""", (now,self._max_attempts))
            row = db.execute("""SELECT event_id,payload,attempt FROM event_jobs
                WHERE state='pending' OR (state='leased' AND expires<=?)
                ORDER BY seq LIMIT 1""", (now,)).fetchone()
            if row is None:
                return None
            event_id,payload,attempt = row
            token = secrets.token_hex(16)
            expires = now + lease_seconds
            db.execute("""UPDATE event_jobs SET state='leased',attempt=?,token=?,expires=?
                WHERE event_id=?""", (attempt+1,token,expires,event_id))
            return Lease(event_id,payload,attempt+1,token,expires)

    def finish(self, lease: Lease, *, success: bool) -> bool:
        """Acknowledge or retry only a current, unexpired lease."""
        if type(lease) is not Lease or type(success) is not bool:
            raise ValueError("invalid lease or outcome")
        self._validate_id(lease.event_id)
        if type(lease.token) is not str or len(lease.token) != 32:
            raise ValueError("invalid lease token")
        with transaction(self._path) as db:
            now = _now(self._clock)
            row = db.execute("""SELECT attempt FROM event_jobs
                WHERE event_id=? AND state='leased' AND token=? AND expires>?""",
                (lease.event_id,lease.token,now)).fetchone()
            if row is None:
                return False
            state = "done" if success else "dead" if row[0] >= self._max_attempts else "pending"
            db.execute("UPDATE event_jobs SET state=?,token=NULL,expires=NULL WHERE event_id=?",
                       (state,lease.event_id))
            return True

    def status(self, event_id: str) -> str | None:
        self._validate_id(event_id)
        with transaction(self._path) as db:
            row = db.execute("SELECT state FROM event_jobs WHERE event_id=?", (event_id,)).fetchone()
            return row[0] if row else None

    def forget_terminal(self, event_id: str) -> bool:
        """Operator-only retention action. Removes the deduplication record."""
        self._validate_id(event_id)
        with transaction(self._path) as db:
            return db.execute("DELETE FROM event_jobs WHERE event_id=? AND state IN ('done','dead')",
                              (event_id,)).rowcount == 1
