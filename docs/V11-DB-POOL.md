# V1.1 SQLite read capability pool

The optional Python host API `vanta.db_pool.SQLiteReadPool` reuses bounded,
exclusive, read-only SQLite connections across requests. This is a synchronous
host API, separate from the existing multi-provider `DatabaseRegistry`. It is
not a guest-language I/O feature or a transparent pool for remote DB drivers.

```python
from vanta.db_pool import SQLiteReadPool

with SQLiteReadPool("/operator/trusted/ledger.sqlite", capacity=4,
                    max_waiters=32, wait_timeout=2.0,
                    query_timeout=5.0) as pool:
    pool.register_read("invoice",
                       "SELECT id, amount FROM invoice WHERE id = ?",
                       (int,), (("id", int), ("amount", int)))
    pool.seal()

    # Request dispatch may select only known operation names and bind values.
    rows = pool.read("invoice", [123], max_rows=10, max_bytes=4096)

    # Release the lease promptly, including upon partial consumption.
    with pool.stream("invoice", [123], batch_size=16,
                     max_rows=10, max_bytes=4096) as batches:
        for batch in batches:
            print(batch)
```

A runnable self-contained example is available via
`python3 -m examples.v11_db_pool`.

## Resource and trust boundaries

- Registration uses the same operation-name, SELECT/WITH, placeholder and
  parameter/result-schema checks as `DatabaseRegistry`. Registration is
  immutable after sealing. Inputs use prepared bound values; no raw request SQL
  or connection object is exposed.
- Only a trusted operator may configure the existing regular local database
  file, approved operation SQL and authorization. No URI options from requests,
  in-memory databases, guest-controlled filesystem paths, or credentials are
  accepted. Use database files and directories that untrusted processes cannot
  mutate or replace. Named operations are not per-user authorization; a host
  must authenticate and authorize selection of operations and rows itself.
- The database is opened with SQLite `mode=ro`, query-only mode, the existing
  read authorizer and trusted-schema off. Extension loading is disabled when
  supported. SQLite statement caching is disabled to avoid retaining previous
  request parameter bindings in cached statements. No credentials are stored
  or accepted. This is not a guarantee of secure erasure from process memory;
  page caches and application results can retain database contents.
- Capacity is 1–32 connections; opening reservations count toward this bound.
  A max of 0–1024 waiting requests can be admitted (0 fails immediately if all
  slots are busy). Admission is not strict FIFO and does not guarantee fairness.
  Waiting acquisition has a separate 1 ms–60 s deadline. Exceeding capacity's
  waiter bound or the acquisition deadline raises sanitized `PoolTimeout`.
- Each exclusive lease uses SQLite busy timeout and a progress handler for
  query deadline (1 ms–60 s) and 10 million VM instructions. Lease time includes
  consumer pauses; a subsequent fetch after the deadline fails. This is not a
  hard end-to-end wall clock promise: SQLite/OS stalls, blocking native I/O,
  lock waits, and caller scheduling are not forcibly interrupted. Close is
  graceful, not preemptive.
- Results are immutable tuple batches containing typed scalars; strict column
  names/types, rows, payload, per-cell and batch limits apply. Payload accounting
  is an estimate, not a Python/SQLite heap or RSS cap. Streaming can deliver
  partial results if a later fetch fails; use `read()` for all-or-nothing
  collection up to its configured limits. The iterator must not be transferred
  across threads and is only valid inside its owning context.
- Cursors close, query authorization/progress hooks reset, and a rollback checks
  for a clean state before reuse. Failed or tainted leases are discarded. On pool
  close, idle connections retire, blocked waiters wake and fail, and active
  leases retire on exit. A serialized SQLite build (`sqlite3.threadsafety == 3`)
  is required to use connections sequentially on different host threads.

`stats()` returns a frozen aggregate snapshot: configured capacity, allocated
(held, opening and idle) slots, idle count, waiting count, cumulative created
and discarded connections (discarded includes shutdown), and closed status.
No SQL, database path or parameter contents are present.

## Scope

The pool has tests against a real local SQLite database for reuse, wait bounds,
concurrent contention, early release, schema and result limits, write and
extension denial, interrupted query, failed connection recovery, and shutdown.
Other database providers, write transactions, remote TLS connection pooling,
async task integration, performance benchmarking and independently audited
sandbox guarantees remain separate future work.
