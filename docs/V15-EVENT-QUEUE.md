# 1.5 development slice: local durable event jobs

```python
from pathlib import Path
from vanta.event_queue import EventQueue
q = EventQueue(Path("operator-private/events.db"), capacity=1000)
q.put("synthetic-order-42", b'{"amount":1200}')
lease = q.claim(lease_seconds=30)
if lease:
    # Perform idempotent work using lease.event_id before acknowledgement.
    q.finish(lease, success=True)
```

A private SQLite database supports bounded immutable byte payloads, deduplicated
event IDs, atomic claims and expiring lease ownership, retries, terminal dead jobs
and manual retention. Independent workers can contend for one database without
simultaneously acquiring the same current lease. A worker that loses its lease
cannot acknowledge it. A crashed worker may cause duplicate effects: use an
idempotent consumer or transactional outbox. Ordering is claim order, not
completion order. Tombstones consume capacity until the operator explicitly
forgets a terminal event; after that deduplication no longer applies.
The queue has a 256 MiB configured payload ceiling, not an RSS or disk ceiling.
Payloads are stored in plaintext. Use a private, encrypted storage volume for
sensitive data, reliable wall clock, and external monitoring. QueueFull,
LedgerUnavailable and validation errors must be handled by the host.
This is a local synchronous durable queue, not Kafka, replicated storage,
exactly-once processing, a distributed compute scheduler or guest I/O.
