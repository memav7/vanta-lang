"""Bounded, trusted-host HTTP ASGI adapter (not an HTTP parser or native server).

A maintained ASGI server/reverse proxy must enforce wire-level request limits,
TLS, connection/concurrency limits, and trusted proxy configuration. This app
adds application-layer validation, policy checks and bounded buffering. Trusted
async callbacks must be cooperative and must not retain secrets or block the
loop. Do not grant Python callbacks or HTTP capabilities to the isolated VM.
"""
from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Awaitable, Callable, Mapping

from .security import CSRFProtection, SecurityError


class AuthMode(Enum):
    PUBLIC = "public"
    BEARER = "bearer"
    COOKIE = "cookie"


_SAFE = frozenset({"GET", "HEAD", "OPTIONS"})
_METHODS = _SAFE | {"POST", "PUT", "PATCH", "DELETE"}
_PATH = re.compile(r"/[A-Za-z0-9._~/-]*\Z")
_NAME = re.compile(rb"[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")
_HOST = re.compile(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::[1-9][0-9]{0,4})?\Z")
_BEARER = re.compile(r"Bearer [A-Za-z0-9._~+/-]+={0,2}\Z")
_CONTENT_TYPES = frozenset({"application/json", "text/plain; charset=utf-8", "application/octet-stream"})


def _canonical_path(path: str) -> bool:
    return (type(path) is str and len(path) <= 2048 and bool(_PATH.fullmatch(path))
            and '//' not in path and not any(part in {'.', '..'} for part in path.split('/')))


def _canonical_host(host: str) -> bool:
    if type(host) is not str or len(host) > 259 or not _HOST.fullmatch(host):
        return False
    name, _, port = host.partition(':')
    return len(name) <= 253 and '..' not in name and (not port or int(port) <= 65535)


@dataclass(frozen=True, slots=True)
class HttpLimits:
    max_headers: int = 48
    max_header_bytes: int = 16384
    max_body_bytes: int = 1024 * 1024
    max_body_chunks: int = 256
    max_response_bytes: int = 1024 * 1024
    max_active: int = 64
    request_timeout: float = 5.0
    send_timeout: float = 2.0

    def __post_init__(self) -> None:
        for value, low, high in ((self.max_headers, 1, 128),
                                 (self.max_header_bytes, 64, 65536),
                                 (self.max_body_bytes, 0, 16 * 1024 * 1024),
                                 (self.max_body_chunks, 1, 4096),
                                 (self.max_response_bytes, 64, 16 * 1024 * 1024),
                                 (self.max_active, 1, 1024)):
            if type(value) is not int or not low <= value <= high:
                raise ValueError("invalid HTTP budget")
        for timeout in (self.request_timeout, self.send_timeout):
            if type(timeout) not in (int, float) or not 0 < timeout <= 60:
                raise ValueError("invalid HTTP timeout")


@dataclass(frozen=True, slots=True)
class Principal:
    """Trusted authentication callback result, never a client-supplied identity."""
    subject: str = field(repr=False)
    session_id: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        for value in (self.subject, self.session_id):
            if value is None:
                continue
            if type(value) is not str or not 1 <= len(value) <= 1024 or not value.isascii() or any(ord(c) < 33 or ord(c) > 126 for c in value):
                raise ValueError("invalid principal")
        if self.subject is None:
            raise ValueError("invalid principal")


@dataclass(frozen=True, slots=True)
class RequestHead:
    method: str
    path: str
    scheme: str
    headers: Mapping[str, str] = field(repr=False)


@dataclass(frozen=True, slots=True)
class Request:
    head: RequestHead
    principal: Principal | None = field(repr=False)
    body: bytes = field(repr=False)
    deadline: float

    def remaining(self) -> float:
        """Budget for cooperative downstream operations on the same event loop."""
        return max(0.0, self.deadline - asyncio.get_running_loop().time())


@dataclass(frozen=True, slots=True)
class Response:
    status: int = 200
    body: bytes = field(default=b"", repr=False)
    content_type: str = "application/octet-stream"

    def __post_init__(self) -> None:
        if (type(self.status) is not int or not 200 <= self.status <= 599
                or type(self.body) is not bytes or type(self.content_type) is not str or self.content_type not in _CONTENT_TYPES
                or (self.status in {204, 205, 304} and self.body)):
            raise ValueError("invalid HTTP response")

    @classmethod
    def json(cls, value: object, *, status: int = 200) -> Response:
        # Serialization of trusted handler output may allocate before the app
        # checks the response cap. Handlers must bound their own construction.
        return cls(status, json.dumps(value, ensure_ascii=True, allow_nan=False,
                                      separators=(",", ":")).encode("ascii"), "application/json")

    @classmethod
    def text(cls, value: str, *, status: int = 200) -> Response:
        return cls(status, value.encode("utf-8"), "text/plain; charset=utf-8")


Authenticator = Callable[[RequestHead], Awaitable[Principal | None]]
Authorizer = Callable[[RequestHead, Principal], Awaitable[bool]]
Handler = Callable[[Request], Awaitable[Response]]


@dataclass(frozen=True, slots=True)
class Route:
    method: str
    path: str
    handler: Handler = field(repr=False)
    auth: AuthMode = AuthMode.BEARER
    authenticate: Authenticator | None = field(default=None, repr=False)
    authorize: Authorizer | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if type(self.method) is not str or self.method not in _METHODS or not _canonical_path(self.path) or not callable(self.handler) or type(self.auth) is not AuthMode:
            raise ValueError("invalid route")
        if self.auth is AuthMode.PUBLIC:
            if self.method not in _SAFE or self.authenticate is not None or self.authorize is not None:
                raise ValueError("public routes must be safe and cannot authenticate")
        elif not callable(self.authenticate) or not callable(self.authorize):
            raise ValueError("protected routes require authentication and authorization")


class _Reject(Exception):
    def __init__(self, status: int):
        self.status = status


class _Disconnected(Exception):
    pass


_ERRORS = MappingProxyType({400: "bad request", 401: "authentication required", 403: "forbidden",
                            404: "not found", 413: "payload too large", 431: "headers too large",
                            500: "internal server error", 503: "busy", 504: "request timed out"})


class HttpApplication:
    """One-loop ASGI app with sealed routes and non-queuing request admission.

    HTTPS is required unless explicitly disabled for local development. No
    proxy headers are interpreted. The ASGI scope must be supplied by a trusted
    server, including scheme and raw_path. No wildcard/parameterized routes,
    query strings, percent-encoded paths, multipart, CORS, or response streaming
    are supported. Safe methods must be read-only in trusted route handlers.
    """
    def __init__(self, routes: tuple[Route, ...], *, allowed_hosts: tuple[str, ...],
                 csrf: CSRFProtection | None = None, limits: HttpLimits = HttpLimits(),
                 require_https: bool = True):
        if (type(routes) is not tuple or not 1 <= len(routes) <= 1024
                or type(allowed_hosts) is not tuple or not 1 <= len(allowed_hosts) <= 64
                or any(not _canonical_host(host) for host in allowed_hosts)
                or type(limits) is not HttpLimits or type(require_https) is not bool):
            raise ValueError("invalid HTTP configuration")
        if csrf is not None and type(csrf) is not CSRFProtection:
            raise ValueError("invalid CSRF policy")
        index = {}
        for route in routes:
            if type(route) is not Route or (route.method, route.path) in index:
                raise ValueError("invalid or duplicate route")
            if not require_https and (route.auth is not AuthMode.PUBLIC or any(host.partition(':')[0] not in {"localhost", "127.0.0.1"} for host in allowed_hosts)):
                raise ValueError("plaintext development is restricted to public loopback routes")
            if route.auth is AuthMode.COOKIE and csrf is None:
                raise ValueError("cookie routes require CSRF policy")
            index[route.method, route.path] = route
        self._routes = MappingProxyType(index)
        self._hosts = frozenset(allowed_hosts)
        self._csrf, self._limits, self._require_https = csrf, limits, require_https
        self._loop = None
        self._active = 0

    def _head(self, scope: Mapping) -> tuple[RequestHead, int | None]:
        method, path, raw_path, scheme = (scope.get(key) for key in ("method", "path", "raw_path", "scheme"))
        if (type(method) is not str or method not in _METHODS or not _canonical_path(path)
                or type(raw_path) is not bytes or raw_path != path.encode("ascii")
                or scope.get("root_path", "") != "" or type(scope.get("query_string", b"")) is not bytes
                or scope.get("query_string", b"") != b""
                or type(scope.get("http_version")) is not str or scope.get("http_version") not in {"1.0", "1.1", "2"}
                or type(scheme) is not str or scheme not in {"http", "https"}):
            raise _Reject(400)
        if self._require_https and scheme != "https":
            raise _Reject(403)
        raw_headers = scope.get("headers")
        if type(raw_headers) not in (tuple, list):
            raise _Reject(400)
        if len(raw_headers) > self._limits.max_headers:
            raise _Reject(431)
        size = 0
        headers: dict[str, str] = {}
        for pair in raw_headers:
            if type(pair) not in (tuple, list) or len(pair) != 2 or any(type(x) is not bytes for x in pair):
                raise _Reject(400)
            raw_name, raw_value = pair
            size += len(raw_name) + len(raw_value) + 4
            if size > self._limits.max_header_bytes:
                raise _Reject(431)
            if not _NAME.fullmatch(raw_name) or any(c < 32 or c > 126 for c in raw_value) or raw_value != raw_value.strip():
                raise _Reject(400)
            name, value = raw_name.decode("ascii").lower(), raw_value.decode("ascii")
            if name in headers:
                raise _Reject(400)
            headers[name] = value
        if headers.get("host") not in self._hosts:
            raise _Reject(403)
        # No ambiguous framing or application-level decompression. For ASGI
        # servers which remove transfer encoding, decoded chunks are bounded too.
        if "transfer-encoding" in headers or "content-encoding" in headers or "upgrade" in headers:
            raise _Reject(400)
        length = None
        if "content-length" in headers:
            raw = headers["content-length"]
            if not re.fullmatch(r"0|[1-9][0-9]{0,9}", raw):
                raise _Reject(400)
            length = int(raw)
            if length > self._limits.max_body_bytes:
                raise _Reject(413)
            if method in _SAFE and length != 0:
                raise _Reject(400)
        return RequestHead(method, path, scheme, MappingProxyType(headers)), length

    async def _authenticate(self, route: Route, head: RequestHead) -> Principal | None:
        cookie, bearer = head.headers.get("cookie"), head.headers.get("authorization")
        if route.auth is AuthMode.PUBLIC:
            if cookie is not None or bearer is not None:
                raise _Reject(403)
            return None
        if route.auth is AuthMode.BEARER:
            if cookie is not None:
                raise _Reject(403)
            if bearer is None or not _BEARER.fullmatch(bearer):
                raise _Reject(401)
        elif not cookie or bearer is not None:
            raise _Reject(403)
        principal = await route.authenticate(head)
        if principal is None:
            raise _Reject(403 if route.auth is AuthMode.COOKIE else 401)
        if type(principal) is not Principal:
            raise _Reject(500)
        if route.auth is AuthMode.COOKIE:
            if principal.session_id is None:
                raise _Reject(403)
            try:
                self._csrf.verify(head.method, principal.session_id,
                                  head.headers.get("x-csrf-token", ""), head.headers)
            except SecurityError:
                raise _Reject(403) from None
        if await route.authorize(head, principal) is not True:
            raise _Reject(403)
        return principal

    async def _body(self, receive, length: int | None, safe: bool) -> bytes:
        buf = bytearray()
        for _ in range(self._limits.max_body_chunks):
            event = await receive()
            if not isinstance(event, Mapping):
                raise _Reject(400)
            if event.get("type") == "http.disconnect":
                raise _Disconnected
            if event.get("type") != "http.request":
                raise _Reject(400)
            chunk, more = event.get("body", b""), event.get("more_body", False)
            if type(chunk) is not bytes or type(more) is not bool:
                raise _Reject(400)
            if len(chunk) > self._limits.max_body_bytes - len(buf):
                raise _Reject(413)
            if (safe and chunk) or (length is not None and len(buf) + len(chunk) > length):
                raise _Reject(400)
            buf.extend(chunk)
            if not more:
                if length is not None and len(buf) != length:
                    raise _Reject(400)
                return bytes(buf)
        raise _Reject(413)

    async def _dispatch(self, scope, receive, deadline: float) -> Response:
        head, length = self._head(scope)
        route = self._routes.get((head.method, head.path))
        if route is None:
            raise _Reject(404)
        principal = await self._authenticate(route, head)
        body = await self._body(receive, length, head.method in _SAFE)
        response = await route.handler(Request(head, principal, body, deadline))
        if type(response) is not Response or len(response.body) > self._limits.max_response_bytes:
            raise _Reject(500)
        return response

    async def _emit(self, scope, send, response: Response) -> None:
        headers = [(b"content-type", response.content_type.encode("ascii")),
                   (b"cache-control", b"no-store"), (b"x-content-type-options", b"nosniff"),
                   (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'"),
                   (b"referrer-policy", b"no-referrer")]
        if response.status not in {204, 304}:
            headers.append((b"content-length", str(len(response.body)).encode("ascii")))
        if scope.get("scheme") == "https":
            headers.append((b"strict-transport-security", b"max-age=31536000"))
        if response.status == 401:
            headers.append((b"www-authenticate", b"Bearer"))
        if response.status == 503:
            headers.append((b"retry-after", b"1"))
        try:
            async with asyncio.timeout(self._limits.send_timeout):
                await send({"type": "http.response.start", "status": response.status, "headers": headers})
                await send({"type": "http.response.body", "body": b"" if scope.get("method") == "HEAD" else response.body, "more_body": False})
        except Exception:
            # Do not attempt a second response after partial delivery or expose
            # transport exception details through the adapter.
            raise RuntimeError("HTTP response transport failed") from None

    async def __call__(self, scope, receive, send) -> None:
        if not isinstance(scope, Mapping) or scope.get("type") != "http":
            raise RuntimeError("HTTP ASGI scope required")
        loop = asyncio.get_running_loop()
        if self._loop is None:
            self._loop = loop
        elif self._loop is not loop:
            raise RuntimeError("HTTP app belongs to another event loop")
        if self._active >= self._limits.max_active:
            await self._emit(scope, send, Response.text(_ERRORS[503], status=503))
            return
        self._active += 1
        try:
            deadline = loop.time() + self._limits.request_timeout
            try:
                async with asyncio.timeout_at(deadline):
                    response = await self._dispatch(scope, receive, deadline)
            except _Disconnected:
                return
            except _Reject as rejected:
                response = Response.text(_ERRORS[rejected.status], status=rejected.status)
            except TimeoutError:
                response = Response.text(_ERRORS[504], status=504)
            except Exception:
                response = Response.text(_ERRORS[500], status=500)
            # A cooperative callback can suppress cancellation; do not publish
            # a late successful result even if the timeout context did not raise.
            if loop.time() >= deadline:
                response = Response.text(_ERRORS[504], status=504)
            await self._emit(scope, send, response)
        finally:
            self._active -= 1
