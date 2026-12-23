import dataclasses
import email.message
import secrets
import struct
import threading
import unittest
from unittest.mock import Mock, patch

from vanta.compute import AESGCM, ResourceLimit, StreamIntegrityError
from vanta.secure_stream import AEADWireStream
from vanta.security import (CredentialBroker, HttpResult, NetworkPolicy,
                            SecureHttpClient, SecurityError, ServiceRule, SecureUploads, UploadPolicy, ScanVerdict)


class LeaseTests(unittest.TestCase):
    def setUp(self):
        self.policy = NetworkPolicy({'payments': ServiceRule('api.example.com',
            paths=('/payments',), methods=frozenset({'GET', 'POST'}))})
        self.client = SecureHttpClient(self.policy)
        self.endpoint = self.policy.approve('payments', '/payments')
        self.token = secrets.token_urlsafe(24)

    def test_expiry_capacity_reclaim_and_close(self):
        broker = CredentialBroker(self.policy, max_leases=1)
        with patch('vanta.security.time.monotonic', return_value=100):
            handle = broker.register('payments', self.token, ttl_seconds=5)
            with self.assertRaises(SecurityError):
                broker.register('payments', self.token)
            with patch.object(self.client, '_request', return_value=HttpResult(200, b'ok')):
                self.assertEqual(broker.request(handle, self.client, self.endpoint).body, b'ok')
        with patch('vanta.security.time.monotonic', return_value=105):
            replacement = broker.register('payments', self.token)
            with patch.object(self.client, '_request') as call:
                with self.assertRaises(SecurityError):
                    broker.request(handle, self.client, self.endpoint)
                call.assert_not_called()
        broker.close()
        broker.close()
        with self.assertRaises(SecurityError):
            broker.request(replacement, self.client, self.endpoint)
        with self.assertRaises(SecurityError):
            broker.register('payments', self.token)

    def test_provider_rotation_and_scope_before_callback(self):
        with CredentialBroker(self.policy) as broker:
            second = secrets.token_urlsafe(24)
            provider = Mock(side_effect=[self.token, second])
            handle = broker.register_provider('payments', provider, paths=('/payments/a',))
            with self.assertRaises(SecurityError):
                broker.request(handle, self.client, self.endpoint)
            provider.assert_not_called()
            approved = self.policy.approve('payments', '/payments/a')
            with patch.object(self.client, '_request', return_value=HttpResult(200, b'ok')) as send:
                broker.request(handle, self.client, approved)
                broker.request(handle, self.client, approved)
                self.assertEqual([x.args[2] for x in send.call_args_list],
                                 ['Bearer ' + self.token, 'Bearer ' + second])
            self.assertNotIn(self.token, repr(handle))
            self.assertNotIn(second, repr(broker))
        with self.assertRaises(SecurityError):
            broker.request(handle, self.client, approved)

    def test_provider_error_invalid_and_foreign_handle(self):
        broker = CredentialBroker(self.policy)
        for provider in [lambda: 'bad\nheader', lambda: b'bad',
                         Mock(side_effect=RuntimeError(self.token))]:
            handle = broker.register_provider('payments', provider)
            with patch.object(self.client, '_request') as send:
                with self.assertRaises(SecurityError) as err:
                    broker.request(handle, self.client, self.endpoint)
                self.assertEqual(str(err.exception), 'credential provider failed')
                send.assert_not_called()
        handle = broker.register('payments', self.token)
        with self.assertRaises(SecurityError):
            CredentialBroker(self.policy).request(handle, self.client, self.endpoint)
        with self.assertRaises(SecurityError):
            broker.request(dataclasses.replace(handle, _id=[]), self.client, self.endpoint)

    def test_revoke_during_provider_and_invalid_scope(self):
        broker = CredentialBroker(self.policy)
        entered, release = threading.Event(), threading.Event()
        def provider():
            entered.set()
            if not release.wait(3):
                raise RuntimeError('test timeout')
            return self.token
        handle = broker.register_provider('payments', provider)
        failure = []
        def run():
            try:
                broker.request(handle, self.client, self.endpoint)
            except SecurityError as exc:
                failure.append(str(exc))
        with patch.object(self.client, '_request') as send:
            thread = threading.Thread(target=run)
            thread.start()
            try:
                self.assertTrue(entered.wait(3))
                broker.revoke(handle)
            finally:
                release.set()
                thread.join(3)
            self.assertFalse(thread.is_alive())
            self.assertEqual(failure, ['credential unavailable'])
            send.assert_not_called()
        for kwargs in [dict(ttl_seconds=0), dict(ttl_seconds=True), dict(ttl_seconds=86401),
                       dict(methods=frozenset({'DELETE'})), dict(paths=()),
                       dict(paths=('/payments/../unsafe',)), dict(methods='GET')]:
            with self.subTest(kwargs=kwargs), self.assertRaises(SecurityError):
                broker.register('payments', self.token, **kwargs)

    def test_expire_during_provider(self):
        broker = CredentialBroker(self.policy)
        now = [100]
        def provider():
            now[0] = 101
            return self.token
        with patch('vanta.security.time.monotonic', side_effect=lambda: now[0]):
            handle = broker.register_provider('payments', provider, ttl_seconds=1)
            with patch.object(self.client, '_request') as send:
                with self.assertRaises(SecurityError):
                    broker.request(handle, self.client, self.endpoint)
                send.assert_not_called()


class FramingHardeningTests(unittest.TestCase):
    def test_transfer_coding_and_status_rejected(self):
        policy = NetworkPolicy({'a': ServiceRule('api.example.com')})
        client = SecureHttpClient(policy)
        for transfers, status, body in [
                (['gzip'], 200, b'x'), (['chunked', 'chunked'], 200, b''),
                (['chunked, gzip'], 200, b''), ([], 101, b''), ([], 204, b'x')]:
            response = Mock(status=status)
            response.headers = email.message.Message()
            for transfer in transfers:
                response.headers.add_header('Transfer-Encoding', transfer)
            response.getheader.return_value = 'identity'
            response.read.return_value = body
            with self.subTest(transfers=transfers, status=status), \
                 patch('vanta.security.resolve_public', return_value=('93.184.216.34',)), \
                 patch('vanta.security._PinnedHTTPSConnection') as conn:
                conn.return_value.getresponse.return_value = response
                with self.assertRaises(SecurityError):
                    client.request(policy.approve('a', '/'))
                conn.return_value.close.assert_called_once()


class UploadQuarantineTests(unittest.TestCase):
    def setUp(self):
        self.scan = Mock(return_value=ScanVerdict.CLEAN)
        self.uploads = SecureUploads(UploadPolicy(max_bytes=64), secrets.token_bytes(32), self.scan)

    def test_chunked_quarantine_equivalent_to_bytes(self):
        source = b'{ "z":1, "a":2 }'
        result = self.uploads.process_stream('data.json', 'application/json',
                                             (bytes([c]) for c in source))
        self.assertEqual(self.scan.call_count, 2)
        self.assertEqual(self.scan.call_args_list[0].args, (source, 'application/json'))
        self.assertEqual(self.scan.call_args_list[1].args, (result.content, 'application/json'))
        self.assertEqual(result, self.uploads.process('data.json', 'application/json', source))
        self.uploads.verify(result)

    def test_reject_before_scanning_on_excess_or_failure(self):
        def failing():
            yield b'{'
            raise OSError('internal source diagnostic')
        for chunks, kwargs in [
                ([b'x'*65], {}), ([b'{}', b'x'*63], {}), ([b'e', b'f'], dict(max_chunks=1)),
                ([b''], {}), ([bytearray(b'{}')], {}), ([], {}), (failing(), {})]:
            self.scan.reset_mock()
            with self.subTest(kwargs=kwargs), self.assertRaises(SecurityError) as err:
                self.uploads.process_stream('data.json', 'application/json', chunks, **kwargs)
            self.assertNotIn('internal source diagnostic', str(err.exception))
            self.scan.assert_not_called()

    def test_filename_policy_before_pull_and_rescan_failure(self):
        source = Mock(side_effect=AssertionError('must not read source'))
        def data():
            yield source()
        with self.assertRaises(SecurityError):
            self.uploads.process_stream('../data.json', 'application/json', data())
        source.assert_not_called()
        self.scan.side_effect = [ScanVerdict.CLEAN, ScanVerdict.UNKNOWN]
        with self.assertRaises(SecurityError):
            self.uploads.process_stream('data.json', 'application/json', [b'{}'])
        self.assertEqual(self.scan.call_count, 2)


@unittest.skipIf(AESGCM is None, 'optional cryptography package missing')
class WireStreamTests(unittest.TestCase):
    def setUp(self):
        self.key = secrets.token_bytes(32)
        self.records = [b'first', b'', b'second', bytes(range(32))]
        self.context = b'session-transaction-1'
        self.stream = AEADWireStream(self.key, max_record_bytes=32, max_chunk_bytes=4096)

    def wire(self):
        return list(self.stream.encode(self.records, context=self.context))

    def test_every_split_and_single_byte_fragmentation(self):
        blob = b''.join(self.wire())
        for split in range(1, len(blob)):
            with self.subTest(split=split):
                self.assertEqual(list(self.stream.decode([blob[:split], blob[split:]], context=self.context)),
                                 self.records)
        self.assertEqual(list(self.stream.decode((bytes([c]) for c in blob), context=self.context)),
                         self.records)

    def test_output_transport_cap_and_backpressure(self):
        stream = AEADWireStream(self.key, max_record_bytes=32, max_chunk_bytes=9)
        calls = []
        def source():
            calls.append(1)
            yield b'abc'
        chunks = stream.encode(source(), context=self.context)
        first = next(chunks)
        self.assertFalse(calls)  # initial header produced without reading source
        chunks = [first, *chunks]
        self.assertEqual(calls, [1])
        self.assertTrue(all(0 < len(c) <= 9 for c in chunks))
        self.assertEqual(list(stream.decode(chunks, context=self.context)), [b'abc'])

    def test_reject_truncation_tamper_reorder_wrong_context_and_trailing(self):
        frames = self.wire()
        blob = b''.join(frames)
        bad = bytearray(blob)
        bad[-1] ^= 1
        cases = [
            frames[:-1], [blob[:-1]], [bytes(bad)],
            [frames[0], frames[2], frames[1], *frames[3:]], [*frames, b'x'],
            [*frames, None], [*frames, b''], [*frames, b'\x00'*4],
            [struct.pack('>I', 0xffffffff)], [frames[0], struct.pack('>I', 0xffffffff)],
            [b'' + b'x'*4097],
        ]
        for data in cases:
            with self.subTest(data=len(data)), self.assertRaises((StreamIntegrityError, ResourceLimit)):
                with self.stream.open_verified(data, context=self.context):
                    self.fail('unverified stream released')
        with self.assertRaises(StreamIntegrityError):
            list(self.stream.decode(frames, context=b'wrong-context'))

    def test_payload_count_and_verify_before_release(self):
        frames = self.wire()
        for limits in [dict(max_plaintext_bytes=4), dict(max_records=2)]:
            with self.subTest(limits=limits):
                constrained = AEADWireStream(self.key, max_record_bytes=32, **limits)
                with self.assertRaises(ResourceLimit):
                    list(constrained.encode(self.records, context=self.context))
                with self.assertRaises(ResourceLimit):
                    with constrained.open_verified(frames, context=self.context):
                        self.fail('limits violation released')
        consumed = []
        def source():
            for frame in frames:
                consumed.append(frame)
                yield frame
        with self.stream.open_verified(source(), context=self.context, memory_threshold=1) as records:
            self.assertEqual(consumed, frames)
            self.assertEqual(list(records), self.records)

    def test_empty_stream_and_opaque_key(self):
        frames = list(self.stream.encode([], context=self.context))
        with self.stream.open_verified(frames, context=self.context) as records:
            self.assertEqual(list(records), [])
        self.assertNotIn(self.key.hex(), repr(self.stream))


if __name__ == '__main__':
    unittest.main()
