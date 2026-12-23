"""Vanta experimental host security primitives (Python 3.12+).

This module is deliberately narrow, fail-closed and not a Python sandbox. Trusted
host code configures policies, providers and scanners. Do not export those host
objects, Python reflection, or internal attributes to untrusted Vanta programs.
Use process isolation, egress controls and managed key providers in production.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import hmac
import http.client
import io
import ipaddress
import json
import re
import secrets
import socket
import ssl
import tempfile
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Callable, Mapping
from urllib.parse import urlsplit


class SecurityError(ValueError):
    """A policy violation. Messages intentionally avoid credentials and payloads."""


_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_HOST = re.compile(r"(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")


def _hostname(value: str) -> str:
    if not isinstance(value, str) or not value.isascii() or value != value.lower():
        raise SecurityError("hostname must be canonical lowercase ASCII")
    if not _HOST.fullmatch(value) or value.rsplit('.', 1)[-1].isdigit():
        raise SecurityError("invalid DNS hostname")
    return value


def _origin(value: str, *, referer: bool = False) -> tuple[str, int]:
    if not isinstance(value, str) or not value.isascii() or any(c.isspace() or ord(c) < 33 for c in value):
        raise SecurityError("invalid origin")
    if "\\" in value or "#" in value:
        raise SecurityError("invalid origin")
    try:
        url = urlsplit(value)
        port = url.port or 443
    except ValueError:
        raise SecurityError("invalid origin") from None
    if (url.scheme != "https" or url.username is not None or url.password is not None
            or not url.hostname or url.hostname != url.netloc.split(':')[0]
            or not (1 <= port <= 65535)):
        raise SecurityError("HTTPS origin required")
    if not referer and (url.path or url.query or '?' in value):
        raise SecurityError("origin must contain only scheme and authority")
    host = _hostname(url.hostname)
    if url.netloc not in {host, f"{host}:{port}"}:
        raise SecurityError("invalid origin authority")
    return host, port


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b'=').decode('ascii')


def _unb64(value: str) -> bytes:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise SecurityError("invalid token")
    try:
        decoded = base64.b64decode(value + '=' * (-len(value) % 4), altchars=b'-_', validate=True)
    except ValueError:
        raise SecurityError("invalid token") from None
    if _b64(decoded) != value:
        raise SecurityError("invalid token")
    return decoded


class CSRFProtection:
    """Authenticated, expiring tokens bound to a trusted session identifier.

    Unsafe cookie-authenticated requests require both token and matching origin
    (Referer is a fallback). Cross-site Fetch Metadata is rejected. Trusted host
    code must provide the session ID, not a client-selected ID, and reject
    duplicate HTTP headers before converting to a mapping. Login/state changes
    need unsafe methods, session rotation, Secure/HttpOnly/SameSite cookies.
    Tokens are not transaction-level replay protection.
    """

    def __init__(self, key: bytes, trusted_origin: str, ttl_seconds: int = 900):
        if not isinstance(key, bytes) or len(key) < 32:
            raise SecurityError("CSRF key must contain at least 32 bytes")
        if not isinstance(ttl_seconds, int) or not 1 <= ttl_seconds <= 86400:
            raise SecurityError("invalid token TTL")
        self._key = key
        self._origin = _origin(trusted_origin)
        self._ttl = ttl_seconds

    def _tag(self, session_id: str, token_body: bytes) -> bytes:
        if not isinstance(session_id, str) or not 1 <= len(session_id) <= 1024:
            raise SecurityError("invalid session identifier")
        sid = session_id.encode('utf-8')
        # Length framing avoids concatenation ambiguity; domain label isolates use.
        return hmac.digest(self._key, b'vanta.csrf.v1\0' + len(sid).to_bytes(4, 'big') + sid + token_body, 'sha256')

    def issue(self, session_id: str) -> str:
        body = int(time.time()).to_bytes(8, 'big') + secrets.token_bytes(24)
        return _b64(body + self._tag(session_id, body))

    def verify(self, method: str, session_id: str, token: str, headers: Mapping[str, str]) -> None:
        if method in _SAFE_METHODS:
            return
        if method not in _UNSAFE_METHODS:
            raise SecurityError("unsupported HTTP method")
        normalized: dict[str, str] = {}
        for name, value in headers.items():
            name = name.lower()
            if name in normalized or not isinstance(value, str) or '\r' in value or '\n' in value:
                raise SecurityError("ambiguous HTTP headers")
            normalized[name] = value
        metadata = normalized.get('sec-fetch-site')
        if metadata is not None and metadata not in {'same-origin', 'same-site', 'none'}:
            raise SecurityError("cross-site or unrecognized request metadata")
        if 'origin' in normalized:
            source = _origin(normalized['origin'])
        elif 'referer' in normalized:
            source = _origin(normalized['referer'], referer=True)
        else:
            raise SecurityError("request origin required")
        if source != self._origin:
            raise SecurityError("untrusted request origin")
        if not isinstance(token, str) or len(token) != 86:
            raise SecurityError("CSRF token required")
        decoded = _unb64(token)
        if len(decoded) != 64:
            raise SecurityError("invalid CSRF token")
        body, presented = decoded[:32], decoded[32:]
        if not hmac.compare_digest(presented, self._tag(session_id, body)):
            raise SecurityError("invalid CSRF token")
        age = int(time.time()) - int.from_bytes(body[:8], 'big')
        if age < 0 or age > self._ttl:
            raise SecurityError("expired CSRF token")


# No URL strings are accepted from application code; services are host-configured.
# This v0.1 path subset deliberately excludes query strings, encoded paths,
# fragments, dot segments, non-ASCII characters, and ambiguous separators.
_PATH = re.compile(r"/[A-Za-z0-9._~/-]*\Z")


def _path(path: str) -> str:
    if (not isinstance(path, str) or len(path) > 2048 or not _PATH.fullmatch(path)
            or '//' in path or any(part in {'.', '..'} for part in path.split('/'))):
        raise SecurityError("path outside supported canonical subset")
    return path


@dataclass(frozen=True, slots=True)
class ServiceRule:
    host: str
    port: int = 443
    paths: tuple[str, ...] = ('/',)
    methods: frozenset[str] = frozenset({'GET'})

    def __post_init__(self):
        _hostname(self.host)
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise SecurityError("invalid service port")
        paths = tuple(_path(p) for p in self.paths)
        methods = frozenset(self.methods)
        if not paths or not methods or not methods <= {'GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE'}:
            raise SecurityError("invalid service policy")
        object.__setattr__(self, 'paths', paths)
        object.__setattr__(self, 'methods', methods)


@dataclass(frozen=True, slots=True)
class ApprovedEndpoint:
    service: str
    path: str
    method: str
    _policy: object = field(repr=False, compare=False)


class NetworkPolicy:
    """Deny-by-default HTTPS service allowlist; trusted deployment owns rules."""

    def __init__(self, services: Mapping[str, ServiceRule] | None = None):
        rules = dict(services or {})
        for name, rule in rules.items():
            if not isinstance(name, str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', name) or type(rule) is not ServiceRule:
                raise SecurityError("invalid service definition")
        self._rules = MappingProxyType(rules)
        self._identity = object()

    def approve(self, service: str, path: str, method: str = 'GET') -> ApprovedEndpoint:
        rule = self._rules.get(service)
        if rule is None or method not in rule.methods:
            raise SecurityError("unapproved service or HTTP method")
        path = _path(path)
        if not any(prefix == '/' or path == prefix or path.startswith(prefix.rstrip('/') + '/') for prefix in rule.paths):
            raise SecurityError("unapproved service path")
        return ApprovedEndpoint(service, path, method, self._identity)

    def _rule(self, endpoint: ApprovedEndpoint) -> ServiceRule:
        if type(endpoint) is not ApprovedEndpoint or endpoint._policy is not self._identity:
            raise SecurityError("endpoint capability invalid")
        self.approve(endpoint.service, endpoint.path, endpoint.method)
        return self._rules[endpoint.service]


_BLOCKED_V6 = tuple(ipaddress.ip_network(n) for n in (
    '::/96', '::ffff:0:0/96', '64:ff9b::/96', '64:ff9b:1::/48',
    '2001::/23', '2001:db8::/32', '2002::/16', '3fff::/20',
))
_GLOBAL_V6 = ipaddress.ip_network('2000::/3')


def _public_ip(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    try:
        if '%' in text:
            raise ValueError
        ip = ipaddress.ip_address(text)
    except ValueError:
        raise SecurityError("invalid resolved address") from None
    if (not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback
            or ip.is_unspecified or ip.is_link_local or ip.is_private):
        raise SecurityError("non-public resolved address blocked")
    if isinstance(ip, ipaddress.IPv6Address) and (ip not in _GLOBAL_V6 or ip.ipv4_mapped is not None or any(ip in n for n in _BLOCKED_V6)):
        raise SecurityError("special-use IPv6 address blocked")
    return ip


def resolve_public(host: str, port: int, resolver: Callable = socket.getaddrinfo) -> tuple[str, ...]:
    """Validate every A/AAAA result, fail on mixed public/private answer sets."""
    _hostname(host)
    try:
        results = resolver(host, port, socket.AF_UNSPEC, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    except OSError:
        raise SecurityError("DNS resolution failed") from None
    if not results or len(results) > 64:
        raise SecurityError("missing or excessive DNS answers")
    ips = []
    for family, _, _, _, sockaddr in results:
        if family not in {socket.AF_INET, socket.AF_INET6} or sockaddr[1] != port:
            raise SecurityError("unexpected DNS answer")
        ip = _public_ip(sockaddr[0])
        if (family == socket.AF_INET) != (ip.version == 4):
            raise SecurityError("DNS address family mismatch")
        if family == socket.AF_INET6 and sockaddr[3] != 0:
            raise SecurityError("scoped IPv6 address blocked")
        value = str(ip)
        if value not in ips:
            ips.append(value)
    return tuple(ips)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """A verified TLS connection to a numeric address, retaining original SNI."""

    def __init__(self, host: str, port: int, ip: str, timeout: float, context: ssl.SSLContext):
        super().__init__(host, port, timeout=timeout, context=context)
        self._ip = _public_ip(ip)

    def connect(self):
        family = socket.AF_INET if self._ip.version == 4 else socket.AF_INET6
        raw = socket.socket(family, socket.SOCK_STREAM)
        raw.settimeout(self.timeout)
        try:
            addr = (str(self._ip), self.port) if family == socket.AF_INET else (str(self._ip), self.port, 0, 0)
            raw.connect(addr)  # numeric sockaddr, no second DNS lookup
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


@dataclass(frozen=True, slots=True)
class HttpResult:
    status: int
    body: bytes


class SecureHttpClient:
    """HTTPS only; no ambient proxies, redirects, user headers, or raw sockets.

    The resolver's own DNS timeout depends on its configuration. A trusted
    deployment should enforce DNS deadlines, egress allowlists, and isolation
    outside this process, including blocking organization-specific routes.
    """

    def __init__(self, policy: NetworkPolicy, *, timeout: float = 5.0, max_response: int = 2_000_000, max_request: int = 1_000_000, resolver: Callable = socket.getaddrinfo):
        if not 0 < timeout <= 60 or not 0 < max_response <= 16_000_000 or not 0 < max_request <= 16_000_000:
            raise SecurityError("invalid HTTP limits")
        self.policy = policy
        self._timeout = timeout
        self._max_response = max_response
        self._max_request = max_request
        self._resolver = resolver
        self._context = ssl.create_default_context()
        self._context.minimum_version = ssl.TLSVersion.TLSv1_2
        self._context.check_hostname = True
        self._context.verify_mode = ssl.CERT_REQUIRED

    def request(self, endpoint: ApprovedEndpoint, body: bytes | None = None) -> HttpResult:
        return self._request(endpoint, body)

    def _request(self, endpoint: ApprovedEndpoint, body: bytes | None, authorization: str | None = None) -> HttpResult:
        rule = self.policy._rule(endpoint)
        if body is not None and (not isinstance(body, bytes) or len(body) > self._max_request or endpoint.method in {'GET', 'HEAD'}):
            raise SecurityError("invalid request body")
        ips = resolve_public(rule.host, rule.port, self._resolver)
        conn = _PinnedHTTPSConnection(rule.host, rule.port, ips[0], self._timeout, self._context)
        headers = {'Accept-Encoding': 'identity', 'Connection': 'close'}
        if body is not None:
            headers['Content-Type'] = 'application/octet-stream'
        if authorization is not None:
            headers['Authorization'] = authorization
        timer = None
        try:
            # Connect and TLS handshake receive socket timeouts; then a separate
            # watchdog bounds aggregate request+response time, including headers.
            conn.connect()
            active = conn.sock
            def abort():
                try:
                    active.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            timer = threading.Timer(self._timeout, abort)
            timer.daemon = True
            timer.start()
            conn.request(endpoint.method, endpoint.path, body=body, headers=headers)
            response = conn.getresponse()
            if 300 <= response.status < 400:
                raise SecurityError("redirects are not allowed")
            if response.getheader('Content-Encoding', 'identity').lower() != 'identity':
                raise SecurityError("unexpected compressed response")
            lengths = response.headers.get_all('Content-Length', [])
            if lengths and response.headers.get_all('Transfer-Encoding', []):
                raise SecurityError("ambiguous response framing")
            if len(lengths) > 1 or (lengths and (not lengths[0].isascii()
                    or not lengths[0].isdigit()
                    or (endpoint.method != "HEAD" and int(lengths[0]) > self._max_response))):
                raise SecurityError("invalid or excessive response content length")
            data = response.read(self._max_response + 1)
            if len(data) > self._max_response:
                raise SecurityError("response size limit exceeded")
            if lengths and endpoint.method != "HEAD" and response.status != 204 and len(data) != int(lengths[0]):
                raise SecurityError("incomplete response body")
            return HttpResult(response.status, data)
        except (OSError, http.client.HTTPException, ValueError) as exc:
            if isinstance(exc, SecurityError):
                raise
            raise SecurityError("secure HTTPS request failed") from None
        finally:
            if timer is not None:
                timer.cancel()
            conn.close()


@dataclass(frozen=True, slots=True, repr=False)
class CredentialHandle:
    _id: bytes = field(repr=False)
    _broker: object = field(repr=False, compare=False)

    def __repr__(self):
        return '<CredentialHandle redacted>'

    __str__ = __repr__

    def __reduce__(self):
        raise SecurityError("credential handle serialization denied")


class CredentialBroker:
    """In-process demonstration; production must isolate managed provider/broker.

    Provider/registration is privileged bootstrap. Application code only gets a
    handle and requests an approved service. There is no raw-secret getter.
    Never expose this host object or its reflection surface to untrusted code.
    """

    def __init__(self, policy: NetworkPolicy):
        self._policy = policy
        self._identity = object()
        self._secrets: dict[bytes, tuple[str, str, frozenset[str], tuple[str, ...]]] = {}

    def register(self, service: str, bearer_token: str, *, methods: frozenset[str] = frozenset({'GET'}), paths: tuple[str, ...] = ('/',)) -> CredentialHandle:
        if not isinstance(bearer_token, str) or not re.fullmatch(r'[A-Za-z0-9._~+/=-]{1,4096}', bearer_token):
            raise SecurityError("invalid credential format")
        if not isinstance(service, str) or service not in self._policy._rules:
            raise SecurityError("unknown credential service")
        handle = CredentialHandle(secrets.token_bytes(32), self._identity)
        self._secrets[handle._id] = (service, bearer_token, frozenset(methods), tuple(_path(p) for p in paths))
        return handle

    def revoke(self, handle: CredentialHandle):
        if type(handle) is not CredentialHandle or handle._broker is not self._identity:
            raise SecurityError("unknown credential handle")
        self._secrets.pop(handle._id, None)

    def request(self, handle: CredentialHandle, client: SecureHttpClient, endpoint: ApprovedEndpoint, body: bytes | None = None) -> HttpResult:
        if (type(handle) is not CredentialHandle or handle._broker is not self._identity
                or type(client) is not SecureHttpClient or client.policy is not self._policy
                or type(endpoint) is not ApprovedEndpoint):
            raise SecurityError("invalid credential capability")
        # Never trust a destination object without validating the current policy.
        client.policy._rule(endpoint)
        credential = self._secrets.get(handle._id)
        if credential is None:
            raise SecurityError("credential unavailable")
        service, token, methods, paths = credential
        if (endpoint.service != service or endpoint.method not in methods or
                not any(p == '/' or endpoint.path == p or endpoint.path.startswith(p.rstrip('/') + '/') for p in paths)):
            raise SecurityError("credential destination denied")
        return client._request(endpoint, body, 'Bearer ' + token)


class ScanVerdict(Enum):
    CLEAN = 'clean'
    MALICIOUS = 'malicious'
    UNKNOWN = 'unknown'


@dataclass(frozen=True, slots=True)
class UploadPolicy:
    allowed: frozenset[str] = frozenset({'json', 'csv'})
    max_bytes: int = 1_000_000
    max_depth: int = 32
    max_nodes: int = 100_000
    max_rows: int = 10_000
    max_columns: int = 100
    max_cell: int = 10_000
    json_keys: frozenset[str] | None = None
    csv_header: tuple[str, ...] | None = None

    def __post_init__(self):
        object.__setattr__(self, 'allowed', frozenset(self.allowed))
        if self.json_keys is not None:
            object.__setattr__(self, 'json_keys', frozenset(self.json_keys))
        if self.csv_header is not None:
            object.__setattr__(self, 'csv_header', tuple(self.csv_header))
        if not self.allowed or not self.allowed <= {'json', 'csv'}:
            raise SecurityError("unsupported upload policy")
        bounds = ((self.max_bytes, 16_000_000), (self.max_depth, 64), (self.max_nodes, 1_000_000), (self.max_rows, 100_000), (self.max_columns, 1000), (self.max_cell, 100_000))
        if any(type(n) is not int or not 1 <= n <= maximum for n, maximum in bounds):
            raise SecurityError("invalid upload processing limits")

    def fingerprint(self) -> str:
        data = {'allowed': sorted(self.allowed), 'max_bytes': self.max_bytes, 'max_depth': self.max_depth,
                'max_nodes': self.max_nodes, 'max_rows': self.max_rows, 'max_columns': self.max_columns,
                'max_cell': self.max_cell, 'json_keys': sorted(self.json_keys) if self.json_keys is not None else None,
                'csv_header': self.csv_header}
        return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


_MIME = {'json': 'application/json', 'csv': 'text/csv'}
_FILENAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,119}\.(json|csv)\Z', re.IGNORECASE)


def _safe_text(data: bytes) -> str:
    try:
        text = data.decode('utf-8-sig', errors='strict')
    except UnicodeDecodeError:
        raise SecurityError("invalid UTF-8 upload") from None
    if any(unicodedata.category(c) in {'Cc', 'Cf', 'Cs'} and c not in '\t\r\n' for c in text):
        raise SecurityError("unsafe control character in upload")
    return text


def _unique_pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise SecurityError("duplicate JSON key")
        result[key] = value
    return result


def _bad_constant(_):
    raise SecurityError("non-finite JSON value")


def _safe_json(text: str, policy: UploadPolicy) -> bytes:
    # Text formats have no reliable magic bytes. Check structure, not labels.
    if text.lstrip()[:1] not in {'[', '{'}:
        raise SecurityError("JSON root must be an object or array")
    try:
        data = json.loads(text, object_pairs_hook=_unique_pairs, parse_constant=_bad_constant)
    except (ValueError, RecursionError) as exc:
        if isinstance(exc, SecurityError):
            raise
        raise SecurityError("invalid JSON structure") from None
    if policy.json_keys is not None and (not isinstance(data, dict) or set(data) != policy.json_keys):
        raise SecurityError("JSON schema keys mismatch")
    stack = [(data, 1)]
    nodes = 0
    while stack:
        item, depth = stack.pop()
        nodes += 1
        if depth > policy.max_depth or nodes > policy.max_nodes:
            raise SecurityError("JSON complexity limit exceeded")
        if isinstance(item, dict):
            stack.extend((x, depth + 1) for x in item.keys())
            stack.extend((x, depth + 1) for x in item.values())
        elif isinstance(item, list):
            stack.extend((x, depth + 1) for x in item)
        elif isinstance(item, str):
            if len(item) > policy.max_cell or any(unicodedata.category(c) in {'Cc', 'Cf', 'Cs'} for c in item):
                raise SecurityError("unsafe JSON string")
    try:
        return json.dumps(data, allow_nan=False, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    except (ValueError, OverflowError, UnicodeEncodeError):
        raise SecurityError("JSON canonicalization failed") from None


def _safe_csv(text: str, policy: UploadPolicy) -> bytes:
    if not text.strip() or '\x00' in text:
        raise SecurityError("empty or invalid CSV")
    reader = csv.reader(io.StringIO(text, newline=''), strict=True)
    output = io.StringIO(newline='')
    writer = csv.writer(output, lineterminator='\r\n', quoting=csv.QUOTE_ALL)
    count = 0
    width = 0
    try:
        for row in reader:
            count += 1
            if count > policy.max_rows or not row or len(row) > policy.max_columns:
                raise SecurityError("CSV dimension limit exceeded")
            if count == 1:
                width = len(row)
                if len(set(row)) != width or any(not c.strip() for c in row):
                    raise SecurityError("invalid CSV headers")
                if policy.csv_header is not None and tuple(row) != policy.csv_header:
                    raise SecurityError("CSV schema mismatch")
            if len(row) != width:
                raise SecurityError("inconsistent CSV record width")
            for cell in row:
                if (len(cell) > policy.max_cell or any(unicodedata.category(c) in {'Cc', 'Cf', 'Cs'} for c in cell)
                        or unicodedata.normalize('NFKC', cell).lstrip().startswith(('=', '+', '-', '@'))):
                    raise SecurityError("unsafe CSV cell or possible spreadsheet formula")
            writer.writerow(row)
            if output.tell() > policy.max_bytes:
                raise SecurityError("sanitized CSV size limit exceeded")
    except csv.Error:
        raise SecurityError("invalid CSV structure") from None
    if count < 2:
        raise SecurityError("CSV header and data row required")
    return output.getvalue().encode('utf-8')


@dataclass(frozen=True, slots=True)
class VerifiedFile:
    mime: str
    original_sha256: str
    sanitized_sha256: str
    policy_fingerprint: str
    content: bytes = field(repr=False)
    attestation: str = field(repr=False)


class SecureUploads:
    """Isolated temporary quarantine and strict JSON/CSV normalization.

    A trusted injected malware scanner must return ScanVerdict.CLEAN for both
    original and reconstructed bytes. No scanner is bundled; configuring an
    always-clean test stub is NOT production malware protection. Python parsing
    is not a process sandbox. Render/upload serving remains a separate boundary.
    """

    def __init__(self, policy: UploadPolicy, key: bytes, scanner: Callable[[bytes, str], ScanVerdict] | None = None):
        if not isinstance(key, bytes) or len(key) < 32:
            raise SecurityError("attestation key must contain at least 32 bytes")
        self.policy = policy
        self._key = key
        self._scanner = scanner

    def _scan(self, data: bytes, mime: str):
        if self._scanner is None:
            raise SecurityError("malware scanner not configured")
        try:
            verdict = self._scanner(data, mime)
        except Exception:
            raise SecurityError("malware scan failed") from None
        if verdict is not ScanVerdict.CLEAN:
            raise SecurityError("upload scan did not return clean verdict")

    def _sign(self, mime, original_hash, sanitized_hash, fingerprint):
        payload = json.dumps([mime, original_hash, sanitized_hash, fingerprint], separators=(',', ':')).encode()
        return hmac.digest(self._key, b'vanta.upload.v1\0' + payload, 'sha256').hex()

    def process(self, filename: str, mime: str, data: bytes) -> VerifiedFile:
        match = _FILENAME.fullmatch(filename) if isinstance(filename, str) else None
        if not match:
            raise SecurityError("unsupported or unsafe upload filename")
        extension = match.group(1).lower()
        if extension not in self.policy.allowed or mime != _MIME[extension]:
            raise SecurityError("file extension or MIME mismatch")
        if type(data) is not bytes or not 0 < len(data) <= self.policy.max_bytes:
            raise SecurityError("upload size limit exceeded")
        with tempfile.TemporaryDirectory(prefix='vanta-quarantine-') as directory:
            # Cryptographically random name; original filename never used as a path.
            path = Path(directory) / secrets.token_hex(16)
            path.write_bytes(data)
            path.chmod(0o600)
            original = path.read_bytes()
            self._scan(original, mime)
            text = _safe_text(original)
            clean = _safe_json(text, self.policy) if extension == 'json' else _safe_csv(text, self.policy)
            if not clean or len(clean) > self.policy.max_bytes:
                raise SecurityError("sanitized file size limit exceeded")
            # Validate canonical output and confirm normalization is idempotent.
            check = _safe_json(_safe_text(clean), self.policy) if extension == 'json' else _safe_csv(_safe_text(clean), self.policy)
            if clean != check:
                raise SecurityError("upload reconstruction failed validation")
            self._scan(clean, mime)
        orig_hash = hashlib.sha256(data).hexdigest()
        clean_hash = hashlib.sha256(clean).hexdigest()
        fingerprint = self.policy.fingerprint()
        return VerifiedFile(mime, orig_hash, clean_hash, fingerprint, clean, self._sign(mime, orig_hash, clean_hash, fingerprint))

    def verify(self, file: VerifiedFile) -> None:
        if type(file) is not VerifiedFile or type(file.content) is not bytes:
            raise SecurityError("invalid verified file")
        if (file.mime not in {_MIME[x] for x in self.policy.allowed} or file.policy_fingerprint != self.policy.fingerprint()
                or len(file.content) > self.policy.max_bytes or hashlib.sha256(file.content).hexdigest() != file.sanitized_sha256):
            raise SecurityError("verified file policy or integrity mismatch")
        expected = self._sign(file.mime, file.original_sha256, file.sanitized_sha256, file.policy_fingerprint)
        if not isinstance(file.attestation, str) or not file.attestation.isascii() or not hmac.compare_digest(expected, file.attestation):
            raise SecurityError("invalid upload attestation")
