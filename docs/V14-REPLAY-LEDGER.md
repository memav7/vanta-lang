# 1.4 development slice: persistent replay ledger

```python
from pathlib import Path
from vanta.replay import ReplayLedger, LedgerUnavailable
ledger = ReplayLedger(Path("operator-private/replay.db"), capacity=10000)
# First verify request authentication, freshness and authorization.
# scope and nonce must come from the authenticated request.
# Reject on False, ValueError, or LedgerUnavailable.
# ledger.consume(scope, nonce, ttl=120)
```

The trusted host creates the private directory in advance. The ledger hashes
scope and high-entropy nonce; it stores no raw request token. SQLite immediate
transactions admit each scoped nonce at most once during its retention window,
including across independently created ledger instances pointing to the same
database. Capacity and TTL are bounded; exhaustion or database failure rejects
new requests. Choose a TTL covering the entire acceptance window and ensure
a synchronized, reliable wall clock (forward clock jumps can expire nonces
early). Authentication and freshness verification must precede consumption.
The caller must not treat a storage error as success. This is single local
database replay detection, not a distributed security protocol, encryption,
or an end-to-end HTTP middleware; disk access and retention are operator
responsibilities. No hard real-time or exact on-disk byte limit is promised.
