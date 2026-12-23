# RC4 secure host capabilities

These are Python **trusted host** APIs, not automatic protections for arbitrary
Vanta programs or frameworks. Retain the original CSRF, DNS-pinned HTTPS,
explicit service allowlist, upload sanitizer and database parameter-binding
controls. Register only narrow, typed guest capabilities. Never expose the
credential broker, key bytes, arbitrary URLs, or raw filesystem access to guests.

## Expiring and revocable credential leases

Keep secret acquisition in the host's secret manager or workload identity adapter.
A provider callback is invoked on each admitted request; the broker does not
cache its result. An operator can revoke a handle, close the broker, or let a
lease expire using a monotonic clock. The provider is not called for denied
destinations. Provider errors and invalid tokens are mapped to a generic error.

```python
from vanta.security import CredentialBroker, NetworkPolicy, ServiceRule, SecureHttpClient

policy = NetworkPolicy({
    "billing": ServiceRule("billing.example.com", paths=("/invoices",))
})
client = SecureHttpClient(policy)

def list_invoices(secret_manager):
    with CredentialBroker(policy, max_leases=64) as broker:
        handle = broker.register_provider(
            "billing", secret_manager.get_billing_access_token,
            paths=("/invoices",), ttl_seconds=60,
        )
        endpoint = policy.approve("billing", "/invoices", "GET")
        return broker.request(handle, client, endpoint)
```

The specific secret-manager integration is supplied by the operator; this example
does not make a real request or include an access token. Static `register`
remains available but now defaults to a 300-second lease rather than an
indefinite lifetime. Both registration APIs accept integer TTLs 1–86,400 seconds;
the default capacity is 1,024 active leases and the allowed capacity is
1–10,000. Expired leases are reclaimed on admission/registration. A method scope
must be a subset of the service policy; path scopes can only further restrict
the existing allowlist. Revoke/close may race with an already admitted operation:
they cannot retract requests admitted before revocation. The provider must be
trusted, thread-safe, and enforce its own deadlines. Python does not guarantee
secret-memory erasure or isolation from privileged same-process inspection.

## Bounded authenticated wire streams

Use `AEADWireStream` for application-layer record encryption **inside TLS** when
end-to-end record authentication or verified batch ingestion is useful. It uses
the existing AES-GCM/HKDF provider with its random stream salt, contextual
binding, authenticated sequence numbers, and mandatory end frame. The additive
wire framing is a four-byte unsigned big-endian length followed by one existing
AEAD frame. It is not interchangeable with unframed `AEADStream` iterables.
Neither the transport nor negotiation is implemented here; client and server must
agree on limits and context externally. Use a unique, authenticated session
or transaction context and independent direction labels. No durable replay
cache, socket integration, multiplexing or key exchange is provided.

```python
from vanta.secure_stream import AEADWireStream

def send(session_key, session_context, payloads, transport):
    stream = AEADWireStream(session_key, max_record_bytes=65536)
    for encrypted_chunk in stream.encode(payloads, context=session_context):
        transport.write(encrypted_chunk)

def receive_all_verified(session_key, session_context, chunks, sink):
    stream = AEADWireStream(session_key, max_record_bytes=65536)
    with stream.open_verified(chunks, context=session_context) as records:
        for record in records:
            sink(record)
```

Send/read nonempty bounded byte chunks. Encoder and incremental decoder are
pull-driven; the decoder handles arbitrary network fragmentation up to the
configured chunk limit. Defaults: 1 MiB plaintext per record, 64 MiB total,
65,536 records and 16,777,220 bytes per input/output transport chunk.
`decode` provides low-latency authenticated records but cannot know whether the
sender's final authenticated end frame is present until the full iterator is
consumed; never treat a partial stream as an atomic committed transaction.
`open_verified` does not expose records until the authenticated end and EOF
have been checked. Its spool is bounded to payload limit plus four bytes per
record, spills to the OS temporary directory above its threshold, and may
temporarily allocate an extra record during rollover. It is not a hard process
RSS bound. The host must secure the temporary directory/volume (plaintext may
spill to disk), configure transport deadlines and impose concurrency/resource
limits. The spool is deleted on context exit but secure erase is not promised.

## Stream uploads into quarantine

```python
from vanta.security import SecureUploads, UploadPolicy

def ingest(filename, claimed_mime, chunk_iterator, host_attestation_key, scanner):
    uploads = SecureUploads(UploadPolicy(), host_attestation_key, scanner)
    verified = uploads.process_stream(filename, claimed_mime, chunk_iterator)
    uploads.verify(verified)
    return verified.content
```

The host supplies a trusted scanner returning `ScanVerdict.CLEAN`,
`MALICIOUS`, or `UNKNOWN`. Missing or non-clean scan results fail closed.
Only the explicitly allowed JSON and CSV formats are accepted, with strict
format/encoding validation, canonical reconstruction, second validation,
rescan and attestation of the sanitized bytes. Filename and MIME are checked
before pulling any source chunk; original intake is bounded by the existing
`UploadPolicy.max_bytes` and a 4,096 nonempty byte chunk default ceiling.
The guest does not control a quarantine path. An incomplete source, excess
bytes or chunks are rejected before scanning or publication. No partial
original or sanitized output is returned. The host should isolate the OS temp
directory and configure transport/scanner deadlines and concurrency caps.
Parsers and scanners still read bounded whole byte objects; this is not an
incremental parser or a generic scanner/CDR for PDF, images, executables or
archives. The convenience `process(bytes)` API uses the same pipeline.

## Verification and known scope limits

Run `python3 -m unittest discover -s tests -p test_rc4_secure_host.py -v` and
`python3 -m unittest discover -s tests -p test_security.py -v`. The new tests use
generated synthetic credentials, mocked pinned HTTPS and offline encryption.
The AEAD tests require the optional cryptography dependency. No production
secret store, live HTTPS server, threat-model review or external penetration
test was exercised by these tests. Secure HTTP also rejects unexpected response
status ranges, duplicate or non-chunked transfer coding, ambiguous framing,
and nonempty bodies for HEAD/204 responses.
