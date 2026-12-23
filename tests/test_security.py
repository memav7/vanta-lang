import dataclasses
import pickle
import secrets
import socket
import ssl
import unittest
from unittest.mock import Mock, patch

from vanta.security import (ApprovedEndpoint, CredentialBroker, CSRFProtection,
    HttpResult, NetworkPolicy, ScanVerdict, SecureHttpClient, SecureUploads,
    SecurityError, ServiceRule, UploadPolicy, resolve_public)


class CSRFTests(unittest.TestCase):
    def setUp(self):
        self.csrf = CSRFProtection(secrets.token_bytes(32), 'https://portal.example.com')
        self.token = self.csrf.issue('session-a')
        self.headers = {'Origin': 'https://portal.example.com', 'Sec-Fetch-Site': 'same-origin'}

    def test_valid_and_safe(self):
        self.csrf.verify('POST', 'session-a', self.token, self.headers)
        self.csrf.verify('GET', '', '', {})
        self.csrf.verify('DELETE', 'session-a', self.token, {'Referer': 'https://portal.example.com/path?ok=yes'})

    def test_wrong_session_or_token(self):
        for sid, token in [('session-b', self.token), ('session-a', self.token[:-1]), ('session-a', '')]:
            with self.subTest(sid=sid), self.assertRaises(SecurityError):
                self.csrf.verify('POST', sid, token, self.headers)
        with self.assertRaises(SecurityError):
            self.csrf.verify('TRACE', 'session-a', self.token, self.headers)

    def test_origin_bypasses(self):
        for origin in ['https://portal.example.com.evil.com', 'null', 'http://portal.example.com',
                       'https://portal.example.com:444', 'https://portal.example.com@evil.com',
                       'https://portal.example.com/', 'https://portal.example.com,https://evil.com']:
            with self.subTest(origin=origin), self.assertRaises(SecurityError):
                self.csrf.verify('POST', 'session-a', self.token, {'Origin': origin})
        with self.assertRaises(SecurityError):
            self.csrf.verify('POST', 'session-a', self.token, {})
        with self.assertRaises(SecurityError):
            self.csrf.verify('POST', 'session-a', self.token, {'Origin': self.headers['Origin'], 'origin': self.headers['Origin']})

    def test_metadata_and_age(self):
        with self.assertRaises(SecurityError):
            self.csrf.verify('POST', 'session-a', self.token, {**self.headers, 'Sec-Fetch-Site': 'cross-site'})
        with patch('vanta.security.time.time', return_value=10**10):
            with self.assertRaises(SecurityError):
                self.csrf.verify('POST', 'session-a', self.token, self.headers)


def dns_answer(ip, port=443):
    family = socket.AF_INET6 if ':' in ip else socket.AF_INET
    addr = (ip, port, 0, 0) if family == socket.AF_INET6 else (ip, port)
    return family, socket.SOCK_STREAM, socket.IPPROTO_TCP, '', addr


class NetworkTests(unittest.TestCase):
    def setUp(self):
        self.policy = NetworkPolicy({'payments': ServiceRule('api.example.com', paths=('/payments',), methods=frozenset({'GET', 'POST'}))})

    def test_deny_by_default(self):
        with self.assertRaises(SecurityError):
            NetworkPolicy().approve('payments', '/payments')
        for path in ['//example.com', '/payments/../secret', '/payments/%2E%2E/secret', '/payments-extra', '/payments?x=y', '/payments\r\n']:
            with self.subTest(path=path), self.assertRaises(SecurityError):
                self.policy.approve('payments', path)
        with self.assertRaises(SecurityError):
            self.policy.approve('payments', '/payments', 'DELETE')
        with self.assertRaises(SecurityError):
            ServiceRule('127.0.0.1')
        with self.assertRaises(SecurityError):
            ServiceRule('api.example.com:443')

    def test_resolution_rejects_special_and_mixed(self):
        for ip in ['127.0.0.1', '10.0.0.1', '169.254.169.254', '100.64.0.1', '224.0.0.1', '192.0.2.1',
                   '::1', '::ffff:8.8.8.8', 'fc00::1', 'fe80::1', 'ff02::1', '2002:0808:0808::1', '64:ff9b::808:808']:
            with self.subTest(ip=ip), self.assertRaises(SecurityError):
                resolve_public('api.example.com', 443, lambda *args: [dns_answer('8.8.8.8'), dns_answer(ip)])
        self.assertEqual(resolve_public('api.example.com', 443, lambda *args: [dns_answer('8.8.8.8'), dns_answer('2606:4700:4700::1111')]), ('8.8.8.8', '2606:4700:4700::1111'))

    def test_policy_capability_binding(self):
        endpoint = self.policy.approve('payments', '/payments')
        self.assertEqual(self.policy._rule(endpoint).host, 'api.example.com')
        for forged in [ApprovedEndpoint('payments', '/payments', 'GET', object()), dataclasses.replace(endpoint, path='/private')]:
            with self.assertRaises(SecurityError):
                self.policy._rule(forged)

    def test_tls_pinning_no_network(self):
        client = SecureHttpClient(self.policy, resolver=lambda *args: [dns_answer('8.8.8.8')])
        self.assertEqual(client._context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(client._context.check_hostname)
        endpoint = self.policy.approve('payments', '/payments')
        with patch('vanta.security._PinnedHTTPSConnection') as conn_cls:
            import email.message
            conn = conn_cls.return_value
            conn.getresponse.return_value.status = 200
            conn.getresponse.return_value.getheader.return_value = 'identity'
            conn.getresponse.return_value.headers = email.message.Message()
            conn.getresponse.return_value.read.return_value = b'ok'
            self.assertEqual(client.request(endpoint), HttpResult(200, b'ok'))
            self.assertEqual(conn_cls.call_args.args[:3], ('api.example.com', 443, '8.8.8.8'))
            conn.getresponse.return_value.status = 302
            with self.assertRaises(SecurityError):
                client.request(endpoint)

    def test_actual_socket_connect_uses_pinned_address_and_sni(self):
        from vanta.security import _PinnedHTTPSConnection
        context = ssl.create_default_context()
        with patch.object(context, 'wrap_socket') as wrap, patch('vanta.security.socket.socket') as raw_cls:
            conn = _PinnedHTTPSConnection('api.example.com', 443, '8.8.8.8', 1, context)
            conn.connect()
            raw_cls.return_value.connect.assert_called_once_with(('8.8.8.8', 443))
            self.assertEqual(wrap.call_args.kwargs['server_hostname'], 'api.example.com')

    def test_credential_handle_binding(self):
        broker = CredentialBroker(self.policy)
        token = secrets.token_urlsafe(24)
        handle = broker.register('payments', token, paths=('/payments',))
        self.assertNotIn(token, repr(handle))
        with self.assertRaises(SecurityError):
            pickle.dumps(handle)
        client = SecureHttpClient(self.policy)
        endpoint = self.policy.approve('payments', '/payments')
        with patch.object(client, '_request', return_value=HttpResult(200, b'OK')) as managed:
            self.assertEqual(broker.request(handle, client, endpoint).body, b'OK')
            self.assertEqual(managed.call_args.args[2], 'Bearer ' + token)
            with self.assertRaises(SecurityError):
                broker.request(handle, client, self.policy.approve('payments', '/payments', 'POST'))
            broker.revoke(handle)
            with self.assertRaises(SecurityError):
                broker.request(handle, client, endpoint)
        other = SecureHttpClient(NetworkPolicy({'payments': ServiceRule('other.example.com')}))
        with self.assertRaises(SecurityError):
            broker.request(handle, other, other.policy.approve('payments', '/'))


class UploadTests(unittest.TestCase):
    def setUp(self):
        # TEST ONLY: no malware claims made by this scanner stub.
        self.scan = Mock(return_value=ScanVerdict.CLEAN)
        self.key = secrets.token_bytes(32)
        self.uploads = SecureUploads(UploadPolicy(), self.key, self.scan)

    def test_json_canonical_and_attestation(self):
        source = b'{ "z": 1, "a": 2 }'
        result = self.uploads.process('report.json', 'application/json', source)
        self.assertEqual(result.content, b'{"a":2,"z":1}')
        self.assertNotEqual(result.original_sha256, result.sanitized_sha256)
        self.assertEqual(self.scan.call_count, 2)
        self.uploads.verify(result)
        with self.assertRaises(SecurityError):
            self.uploads.verify(dataclasses.replace(result, content=b'{}'))
        with self.assertRaises(SecurityError):
            self.uploads.verify(dataclasses.replace(result, original_sha256='bad'))
        with self.assertRaises(SecurityError):
            SecureUploads(UploadPolicy(), secrets.token_bytes(32), self.scan).verify(result)

    def test_mime_filename_and_malformed_formats(self):
        for name, mime, data in [('../a.json', 'application/json', b'{}'), ('a.php.json', 'application/json', b'{}'),
                ('a.json', 'text/csv', b'{}'), ('a.zip', 'application/zip', b'PK\x03\x04'),
                ('a.json', 'application/json', b'%PDF-1.0'), ('a.json', 'application/json', b'{"a":1,"a":2}'),
                ('a.json', 'application/json', b'{"a": NaN}'), ('a.json', 'application/json', b'{"a": 1e999}'),
                ('a.json', 'application/json', b'{"a": "\\u0000"}'), ('a.json', 'application/json', b'{} trailing'),
                ('a.csv', 'text/csv', b'one,two\n1'), ('a.csv', 'text/csv', b'PK\x00\x03\x04')]:
            with self.subTest(name=name, data=data), self.assertRaises(SecurityError):
                self.uploads.process(name, mime, data)

    def test_csv_formula_rejection(self):
        for cell in ['=1+1', ' +1+1', '-1+1', '@SUM(A1)', '\t=1+1', '＝1+1', '\u200b=1+1']:
            with self.subTest(cell=cell), self.assertRaises(SecurityError):
                self.uploads.process('data.csv', 'text/csv', ('name,value\nuser,' + cell).encode())
        result = self.uploads.process('data.csv', 'text/csv', b'name,value\nuser,12\n')
        self.assertEqual(result.content, b'"name","value"\r\n"user","12"\r\n')
        self.uploads.verify(result)

    def test_fail_closed_scanner_and_schema(self):
        for scanner in [None, lambda *_: ScanVerdict.UNKNOWN, lambda *_: ScanVerdict.MALICIOUS, lambda *_: True]:
            with self.assertRaises(SecurityError):
                SecureUploads(UploadPolicy(), self.key, scanner).process('data.json', 'application/json', b'{}')
        file = SecureUploads(UploadPolicy(json_keys=frozenset({'status'})), self.key, self.scan)
        with self.assertRaises(SecurityError):
            file.process('data.json', 'application/json', b'{"other":1}')
        with self.assertRaises(SecurityError):
            SecureUploads(UploadPolicy(max_bytes=5), self.key, self.scan).process('data.json', 'application/json', b'{"a":1}')
        with self.assertRaises(SecurityError):
            SecureUploads(UploadPolicy(max_depth=2), self.key, self.scan).process('data.json', 'application/json', b'[[[1]]]')


if __name__ == '__main__':
    unittest.main()
