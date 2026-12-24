# Vanta 1.1 bounded host HTTP adapter

`vanta.http_app` is an asynchronous HTTP application adapter for a **trusted
ASGI server**. It is a Python host capability, not a new Vanta guest instruction,
a raw HTTP parser, a production server, or a native HTTP/2 implementation. A
maintained external server terminates TLS and parses the wire protocol. The
adapter never supplies HTTP or Python callbacks to the strict guest VM.

## Development smoke test

With optional Uvicorn installed, from source root:

```sh
python -m uvicorn examples.v11_http:app --host 127.0.0.1 --port 8000 --lifespan off --no-proxy-headers --no-access-log
curl --fail http://127.0.0.1:8000/status
```

The demo has only a read-only route and no credentials. Plain HTTP is disabled
by default; opting out requires all routes to be public and all allowlisted
hosts to be `localhost` or `127.0.0.1` (optionally with a port). This is only a
configuration guard: **the operator must bind the development server to
loopback**. It is not a network-level access restriction.

## Hosted authenticated service

```python
from vanta.http_app import HttpApplication, HttpLimits, Route, AuthMode, Response


def make_app(authenticate, authorize):
    # Trusted host supplies async credential verifier and authorization policy.
    # No tokens, encryption keys, or credentials are embedded in source.
    async def submit(req):
        # Validate domain data and any resource-level permissions before use.
        return Response.json({"bytes": len(req.body)})

    return HttpApplication(
        (Route("POST", "/submit", submit, AuthMode.BEARER,
               authenticate, authorize),),
        allowed_hosts=("api.example.test",),
        limits=HttpLimits(max_body_bytes=64 * 1024, max_active=32),
    )
```

Routes require an exact method/path pair. Default authentication mode is
`AuthMode.BEARER`, requiring a host-supplied async `authenticate(head)` returning
`Principal(subject)` or `None`, and async `authorize(head, principal)` returning
exactly `True` to permit a request. This validates the authorization policy
response, not the token itself: provide a credential verifier integrated with
an appropriate identity provider or secret manager, and verify permissions for
all affected resources, including those named in the body. Authentication and
route-level authorization occur before body consumption. The application does
not issue credentials or implement JWT/OIDC validation.

For `AuthMode.COOKIE`, supply a `CSRFProtection` policy initialized with secret
material from your host secret manager, configured for the service's trusted
HTTPS origin. The authenticator verifies the cookie and returns
`Principal(subject, session_id=...)` using the *verified* session identity, not
a client-chosen ID. Unsafe methods require the existing CSRF policy's
session-bound token (`x-csrf-token` request header) and origin checks. The host
must issue that token securely and manage cookie/session lifecycle, including
`Secure`, `HttpOnly` and appropriate `SameSite` attributes. CSRF protection is
not an authentication system or a guarantee of single-use/replay prevention.
Bearer routes reject cookies; cookie routes reject bearer credentials. Public
routes accept only GET, HEAD or OPTIONS and reject any cookie/authorization
header. Safe methods must be implemented read-only by trusted handlers.

## Limits and behavior

| Budget | Default | Configurable maximum |
|---|---:|---:|
| Header count | 48 | 128 |
| Header bytes | 16 KiB | 64 KiB |
| Buffered request body | 1 MiB | 16 MiB |
| ASGI request body messages | 256 | 4096 |
| Response bytes | 1 MiB | 16 MiB |
| Concurrent admitted requests per event loop | 64 | 1024 |
| Request receive/auth/handler deadline | 5s | 60s |
| Separate response send deadline | 2s | 60s |

The router is sealed after construction. Paths must be canonical, ASCII,
no percent encoding, repeated slash, or dot segment; raw ASGI path must match
the decoded path exactly. Headers must be unambiguous printable ASCII with no
leading/trailing whitespace, duplicate names, or unsupported framing (e.g.
transfer-encoding when exposed, content-encoding, upgrade). Declared
`Content-Length` must match received bytes. Body length and message-count
budgets apply even without a content length. Safe methods cannot have bodies.
Host header must exactly match the explicit allowlist. Query strings, root
path rewriting, route templates, multipart parsing, CORS and live response
streaming are intentionally unsupported in this release.

`Request` exposes immutable metadata/headers, a verified `Principal`, bytes
body and `remaining()` for cooperative downstream deadlines. `Response`
accepts bytes with a restricted set of content types, or `Response.json` and
`Response.text`; responses carry no-store, nosniff, restrictive content
security policy, no-referrer, and (for HTTPS) HSTS. A failed request returns
fixed messages rather than exception details; a disconnected body stream
ends without trying to respond. Overload rejects admission with 503 rather
than queueing. HEAD requires an explicit route and omits response body. No
arbitrary response headers or service-generated cookies are exposed.

## Operational boundary

Configure an independently maintained ASGI server or reverse proxy with valid
TLS certificates, verified trusted proxy rules (or disable forwarded headers),
strict HTTP parsing, header/body/connection/time limits, and sanitized logging.
The adapter requires a trusted `http` scope including `raw_path`; it does not
interpret forwarded headers or serve ASGI lifespan/websocket. Incoming ASGI
messages already parsed by the server may have been allocated before this
adapter sees them; enforce upstream limits too. Bounded buffers may temporarily
have multiple copies; limits are logical byte limits, not hard process RSS
quotas. Rejected response sends are separately bounded but also require
upstream concurrency limits. Application handlers and authentication callbacks
are trusted, cooperative async Python, not adversarial code; in-process
cancellation cannot preempt blocking compute or prevent prior side effects.
Handlers must bound response construction and avoid leakage of secrets in
application-level logs or errors. Existing Vanta upload sanitization, secure
streaming and outbound SSRF controls remain separate host components.

## Validation

`python -m unittest discover -s tests -p test_http_app.py -v` runs synthetic
ASGI malformed-input, auth/CSRF/authorization, memory-admission, timeout and
failure tests, plus an optional real Uvicorn loopback integration. The latter
uses public plaintext development HTTP, not TLS or an HTTP/2/performance
certification. It skips if Uvicorn or loopback sockets are unavailable.
