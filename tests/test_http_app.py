import asyncio
from contextlib import closing
import hmac
import http.client
import importlib.util
import json
import secrets
import socket
import threading
import time
import unittest

from vanta.http_app import (AuthMode, HttpApplication, HttpLimits, Principal,
                            Response, Route)
from vanta.security import CSRFProtection


def scope(method="GET", path="/status", headers=None, **changes):
    result = {"type": "http", "http_version": "1.1", "method": method,
              "path": path, "raw_path": path.encode("ascii"), "scheme": "https",
              "query_string": b"", "headers": list(headers if headers is not None else [(b"host", b"example.test")])}
    result.update(changes)
    return result


def message(data=b"", more=False):
    return {"type": "http.request", "body": data, "more_body": more}


async def request(app, req, events=None):
    messages = iter(events if events is not None else [message()])
    sent = []
    reads = 0

    async def receive():
        nonlocal reads
        reads += 1
        try:
            return next(messages)
        except StopIteration:
            raise AssertionError("unexpected receive") from None

    async def send(event):
        sent.append(event)

    await app(req, receive, send)
    return sent, reads


async def ok(_):
    return Response.json({"ok": True})


class HTTPTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.token = secrets.token_urlsafe(24)
        self.session = secrets.token_urlsafe(24)
        self.csrf = CSRFProtection(secrets.token_bytes(32), "https://example.test")
        self.head_repr = None
        self.handler_count = 0

        async def bearer_auth(head):
            self.head_repr = repr(head)
            return Principal("user") if hmac.compare_digest(head.headers.get("authorization", ""), "Bearer " + self.token) else None

        async def cookie_auth(head):
            return Principal("user", self.session) if hmac.compare_digest(head.headers.get("cookie", ""), "sid=" + self.session) else None

        async def authorize(head, principal):
            return principal.subject == "user"

        async def echo(req):
            self.handler_count += 1
            self.assertGreater(req.remaining(), 0)
            self.assertEqual(req.principal.subject, "user")
            self.assertNotIn(self.token, repr(req))
            self.assertNotIn(self.session, repr(req))
            return Response.json({"bytes": len(req.body)})

        self.routes = (Route("GET", "/status", ok, AuthMode.PUBLIC),
                       Route("HEAD", "/status", ok, AuthMode.PUBLIC),
                       Route("POST", "/submit", echo, AuthMode.BEARER, bearer_auth, authorize),
                       Route("POST", "/cookie", echo, AuthMode.COOKIE, cookie_auth, authorize))
        self.app = HttpApplication(self.routes, allowed_hosts=("example.test",), csrf=self.csrf,
                                   limits=HttpLimits(max_body_bytes=16, max_body_chunks=3,
                                                     max_headers=8, max_header_bytes=512,
                                                     max_response_bytes=64))

    def auth_headers(self, *, cookie=False):
        extra = (b"cookie", ("sid=" + self.session).encode()) if cookie else (b"authorization", ("Bearer " + self.token).encode())
        return [(b"host", b"example.test"), extra]

    def assert_response(self, events, status):
        self.assertEqual([event["type"] for event in events], ["http.response.start", "http.response.body"])
        self.assertEqual(events[0]["status"], status)
        self.assertIsInstance(events[1]["body"], bytes)
        self.assertNotIn(self.token.encode(), events[1]["body"])
        self.assertNotIn(self.session.encode(), events[1]["body"])
        self.assertEqual(dict(events[0]["headers"])[b"x-content-type-options"], b"nosniff")

    async def test_public_route_and_head(self):
        events, reads = await request(self.app, scope())
        self.assert_response(events, 200)
        self.assertEqual(json.loads(events[1]["body"]), {"ok": True})
        self.assertEqual(reads, 1)
        self.assertEqual(dict(events[0]["headers"])[b"cache-control"], b"no-store")
        self.assertIn(b"strict-transport-security", dict(events[0]["headers"]))
        events, _ = await request(self.app, scope("HEAD"))
        self.assert_response(events, 200)
        self.assertEqual(events[1]["body"], b"")
        self.assertEqual(dict(events[0]["headers"])[b"content-length"], b"11")
        events, reads = await request(self.app, scope(path="/missing"))
        self.assert_response(events, 404)
        self.assertEqual(reads, 0)

    async def test_bearer_auth_and_bounded_chunk_assembly(self):
        headers = self.auth_headers() + [(b"content-length", b"5")]
        events, reads = await request(self.app, scope("POST", "/submit", headers), [message(b"ab", True), message(b"cde")])
        self.assert_response(events, 200)
        self.assertEqual(json.loads(events[1]["body"]), {"bytes": 5})
        self.assertEqual(reads, 2)
        self.assertEqual(self.handler_count, 1)
        self.assertNotIn(self.token, self.head_repr)
        for header in (None, (b"authorization", b"Basic fake"), (b"authorization", b"Bearer invalid")):
            headers = [(b"host", b"example.test")] + ([header] if header else [])
            events, reads = await request(self.app, scope("POST", "/submit", headers))
            self.assert_response(events, 401)
            self.assertEqual(reads, 0)
        events, _ = await request(self.app, scope("POST", "/submit", self.auth_headers() + [(b"cookie", b"x=1")]))
        self.assert_response(events, 403)
        events, _ = await request(self.app, scope(headers=self.auth_headers(cookie=True)))
        self.assert_response(events, 403)
        self.assertEqual(self.handler_count, 1)

    async def test_cookie_csrf_authentication_and_origin(self):
        origin = [(b"origin", b"https://example.test")]
        valid = (b"x-csrf-token", self.csrf.issue(self.session).encode())
        other = (b"x-csrf-token", self.csrf.issue(secrets.token_urlsafe(16)).encode())
        cases = [([], 403), (origin, 403), ([valid], 403), (origin + [other], 403),
                 ([(b"origin", b"https://attacker.test"), valid], 403),
                 (origin + [valid, (b"sec-fetch-site", b"cross-site")], 403),
                 (origin + [valid], 200)]
        for extra, expected in cases:
            with self.subTest(expected=expected, headers=[p[0] for p in extra]):
                events, reads = await request(self.app, scope("POST", "/cookie", self.auth_headers(cookie=True) + extra), [message(b"x")])
                self.assert_response(events, expected)
                self.assertEqual(reads, int(expected == 200))
        self.assertEqual(self.handler_count, 1)

    async def test_strict_scope_paths_hosts_and_headers(self):
        base = [(b"host", b"example.test")]
        bad_scopes = [scope(scheme="http"), scope(raw_path=b"/%73tatus"), scope(path="/../status"),
                      scope(path="//status"), scope(query_string=b"x=1"), scope(root_path="/prefix"),
                      scope(method="get"), scope(method="TRACE"), scope(headers=[(b"host", b"bad.test")]),
                      scope(headers=base + [(b"HOST", b"example.test")]), scope(headers=base + [(b"x", b"1\r\n2")]),
                      scope(headers=base + [(b"invalid name", b"x")]), scope(headers=base + [(b"x", b" x")]),
                      scope(headers=base + [(b"transfer-encoding", b"chunked")]),
                      scope(headers=base + [(b"content-encoding", b"gzip")])]
        for req in bad_scopes:
            events, reads = await request(self.app, req)
            self.assertIn(events[0]["status"], {400, 403})
            self.assertEqual(reads, 0)
        for headers in (base + [(b"x", b"a" * 600)], base + [(f"x{i}".encode(), b"1") for i in range(8)]):
            events, reads = await request(self.app, scope(headers=headers))
            self.assert_response(events, 431)
            self.assertEqual(reads, 0)

    async def test_body_limits_and_exact_framing(self):
        for length, events, expected in ((b"17", [message()], 413), (b"00", [message()], 400),
                                         (b"1, 1", [message()], 400), (b"+1", [message()], 400),
                                         (b"2", [message(b"x")], 400), (b"1", [message(b"xyz")], 400),
                                         (None, [message(b"x" * 17)], 413),
                                         (None, [message(b"", True)] * 3, 413),
                                         (None, [{"type": "http.request", "body": bytearray(b"x")}], 400),
                                         (None, [message(b"x", "true")], 400)):
            headers = self.auth_headers() + ([(b"content-length", length)] if length is not None else [])
            with self.subTest(length=length, expected=expected):
                reply, _ = await request(self.app, scope("POST", "/submit", headers), events)
                self.assert_response(reply, expected)
        reply, _ = await request(self.app, scope(), [message(b"x")])
        self.assert_response(reply, 400)
        self.assertEqual(self.handler_count, 0)

    async def test_authorization_failure_and_response_errors(self):
        async def auth(_):
            return Principal("user")

        async def deny(head, principal):
            return "yes"  # truthy, but not the explicitly authorized True

        async def huge(_):
            return Response(body=b"x" * 65)

        async def fail(_):
            raise ValueError(self.token)

        app = HttpApplication((Route("POST", "/secret", ok, AuthMode.BEARER, auth, deny),
                               Route("GET", "/huge", huge, AuthMode.PUBLIC),
                               Route("GET", "/fail", fail, AuthMode.PUBLIC)),
                              allowed_hosts=("example.test",), limits=HttpLimits(max_response_bytes=64))
        reply, reads = await request(app, scope("POST", "/secret", self.auth_headers()))
        self.assert_response(reply, 403)
        self.assertEqual(reads, 0)
        for path in ("/huge", "/fail"):
            reply, _ = await request(app, scope(path=path))
            self.assert_response(reply, 500)
            self.assertEqual(reply[1]["body"], b"internal server error")

    async def test_admission_deadline_disconnect_and_cancel_cleanup(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def slow(_):
            entered.set()
            await release.wait()
            return Response.text("done")

        app = HttpApplication((Route("GET", "/status", slow, AuthMode.PUBLIC),),
                              allowed_hosts=("example.test",), limits=HttpLimits(max_active=1, request_timeout=.08))
        first = asyncio.create_task(request(app, scope()))
        await asyncio.wait_for(entered.wait(), 1)
        reply, reads = await request(app, scope())
        self.assert_response(reply, 503)
        self.assertEqual(reads, 0)
        reply, _ = await first
        self.assert_response(reply, 504)
        reply, _ = await request(app, scope(), [{"type": "http.disconnect"}])
        self.assertEqual(reply, [])
        entered.clear()
        first = asyncio.create_task(request(app, scope()))
        await asyncio.wait_for(entered.wait(), 1)
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        release.set()
        reply, _ = await request(app, scope())
        self.assert_response(reply, 200)

    async def test_slow_receive_and_send_are_bounded(self):
        app = HttpApplication((Route("GET", "/status", ok, AuthMode.PUBLIC),),
                              allowed_hosts=("example.test",), limits=HttpLimits(request_timeout=.02, send_timeout=.02))
        sent = []

        async def receive():
            await asyncio.Event().wait()

        async def send(event):
            sent.append(event)

        await asyncio.wait_for(app(scope(), receive, send), 1)
        self.assert_response(sent, 504)

        async def fixed_receive():
            return message()

        async def blocked_send(_):
            await asyncio.Event().wait()

        with self.assertRaisesRegex(RuntimeError, "HTTP response transport failed"):
            await asyncio.wait_for(app(scope(), fixed_receive, blocked_send), 1)
        reply, _ = await request(app, scope())
        self.assert_response(reply, 200)

    def test_invalid_configuration(self):
        for kwargs in ({"max_active": True}, {"max_body_bytes": -1}, {"request_timeout": float("nan")}, {"send_timeout": 0}):
            with self.assertRaises(ValueError):
                HttpLimits(**kwargs)
        with self.assertRaises(ValueError):
            Route("POST", "/status", ok, AuthMode.PUBLIC)
        with self.assertRaises(ValueError):
            Route("GET", "/status", ok)
        with self.assertRaises(ValueError):
            HttpApplication((self.routes[0], self.routes[0]), allowed_hosts=("example.test",))
        with self.assertRaises(ValueError):
            HttpApplication(self.routes, allowed_hosts=("example.test",))
        with self.assertRaises(ValueError):
            HttpApplication(self.routes, allowed_hosts=("example.test",), csrf=self.csrf, require_https=False)
        with self.assertRaises(ValueError):
            HttpApplication((self.routes[0],), allowed_hosts=("example.test/path",))
        with self.assertRaises(ValueError):
            Response(status=204, body=b"x")
        with self.assertRaises(ValueError):
            Response(content_type="text/html")


@unittest.skipUnless(importlib.util.find_spec("uvicorn"), "optional Uvicorn not installed")
class LoopbackHTTPTests(unittest.TestCase):
    def test_real_loopback_server(self):
        import uvicorn
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("127.0.0.1", 0))
        except OSError:
            sock.close()
            self.skipTest("loopback socket unavailable in this environment")
        port = sock.getsockname()[1]
        app = HttpApplication((Route("GET", "/status", ok, AuthMode.PUBLIC),),
                              allowed_hosts=(f"127.0.0.1:{port}",), require_https=False)
        config = uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="off", proxy_headers=False,
                                access_log=False, log_level="critical")
        server = uvicorn.Server(config)
        thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 3
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertTrue(server.started)
            with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=2)) as client:
                client.request("GET", "/status")
                reply = client.getresponse()
                self.assertEqual(reply.status, 200)
                self.assertEqual(json.loads(reply.read()), {"ok": True})
                self.assertEqual(reply.getheader("x-content-type-options"), "nosniff")
                self.assertIsNone(reply.getheader("strict-transport-security"))
        finally:
            server.should_exit = True
            thread.join(timeout=3)
            sock.close()
            self.assertFalse(thread.is_alive(), "loopback test server failed to stop")
