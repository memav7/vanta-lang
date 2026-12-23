import dataclasses
import itertools
import os
import sqlite3
import tempfile
import unittest

from vanta.compute import (
    AEADStream, CryptoUnavailable, FrozenRecord, PersistentVector, ResourceLimit, SafeDatabase,
    StreamIntegrityError, batches, binary_search, buffered_stream, event_windows, freeze,
    parallel_map, sort_bounded, top_k,
)


def square(n):
    return n * n


class ImmutabilityTests(unittest.TestCase):
    def test_chunk_sharing_and_state_preservation(self):
        source = PersistentVector.from_iterable(range(70))
        changed = source.set(37, 1000)
        self.assertEqual(source[37], 37)
        self.assertEqual(changed[37], 1000)
        self.assertIs(source._chunks[0], changed._chunks[0])
        self.assertIs(source._chunks[-1], changed._chunks[-1])
        appended = source.append(70)
        self.assertEqual(tuple(appended), tuple(range(71)))
        self.assertEqual(len(source), 70)
        self.assertIs(source._chunks[0], appended._chunks[0])
        with self.assertRaises(dataclasses.FrozenInstanceError):
            source._size = 0

    def test_deep_freeze_and_vector_limit(self):
        value = {'name': ['old'], 'nested': {'x': 1}}
        old = freeze(value)
        value['name'][0] = 'new'
        value['nested']['x'] = 2
        self.assertEqual(old['name'], ('old',))
        self.assertEqual(old['nested']['x'], 1)
        self.assertEqual(old.with_field('name', ['new'])['name'], ('new',))
        with self.assertRaises(ResourceLimit):
            PersistentVector.from_iterable(itertools.count(), max_items=3)


class ComputeTests(unittest.TestCase):
    def test_algorithms(self):
        self.assertEqual(sort_bounded([9, 1, 4, 4, 0]), (0, 1, 4, 4, 9))
        self.assertEqual(sort_bounded(['a', 'b', 'cc'], key=len), ('a', 'b', 'cc'))
        self.assertEqual(binary_search([0, 1, 4, 4, 9], 4), 2)
        self.assertEqual(binary_search([0, 1, 4, 4, 9], 5), -1)
        self.assertEqual(top_k(iter(range(1000)), 3), (999, 998, 997))
        self.assertEqual(top_k(iter(range(1000)), 3, largest=False), (0, 1, 2))
        with self.assertRaises(ResourceLimit):
            sort_bounded(itertools.count(), max_items=7)

    def test_bounded_parallel_map_and_error(self):
        seen = []
        def source():
            for n in range(30):
                seen.append(n)
                yield n
        iterator = parallel_map(square, source(), workers=2, max_pending=3)
        self.assertEqual(next(iterator), 0)
        self.assertEqual(len(seen), 3)
        self.assertEqual(tuple(iterator), tuple(n*n for n in range(1, 30)))
        def fail(n):
            if n == 2:
                raise RuntimeError('worker failure')
            return n
        with self.assertRaisesRegex(RuntimeError, 'worker failure'):
            tuple(parallel_map(fail, range(5), workers=2, max_pending=2))

    def test_process_backend(self):
        self.assertEqual(tuple(parallel_map(square, range(5), workers=2, max_pending=2, mode='process')),
                         (0, 1, 4, 9, 16))

    def test_stream_batches_windows_and_error(self):
        self.assertEqual(tuple(batches(range(7), 3)), ((0,1,2), (3,4,5), (6,)))
        self.assertEqual(tuple(event_windows([1., 3., 5., 9., 17.], lambda x:x, seconds=5)),
                         ((0, (1., 3.)), (5, (5., 9.)), (15, (17.,))))
        with self.assertRaises(ResourceLimit):
            tuple(event_windows([1, 2, 3], lambda x:x, seconds=5, max_items=2))
        with self.assertRaisesRegex(ValueError, 'non-decreasing'):
            tuple(event_windows([2,1], lambda x:x, seconds=5))
        def source():
            yield 1
            raise RuntimeError('producer failure')
        stream = buffered_stream(source(), capacity=1)
        self.assertEqual(next(stream), 1)
        with self.assertRaisesRegex(RuntimeError, 'producer failure'):
            next(stream)
        self.assertEqual(tuple(buffered_stream(range(100), capacity=2)), tuple(range(100)))


class EncryptionTests(unittest.TestCase):
    def setUp(self):
        try:
            self.cipher = AEADStream(os.urandom(32), max_record_bytes=16)
        except CryptoUnavailable:
            self.skipTest('optional cryptography package not installed')

    def test_round_trip_unique_headers_and_context(self):
        source = [b'approved', b'', b'transaction']
        first = list(self.cipher.encrypt(source, context=b'payments'))
        second = list(self.cipher.encrypt(source, context=b'payments'))
        self.assertNotEqual(first[0], second[0])
        self.assertNotEqual(first[1], second[1])
        self.assertEqual(list(self.cipher.decrypt(first, context=b'payments')), source)
        with self.assertRaises(StreamIntegrityError):
            list(self.cipher.decrypt(first, context=b'wrong'))
        self.assertEqual(list(self.cipher.decrypt(list(self.cipher.encrypt([])))), [])
        self.assertIn('REDACTED', repr(self.cipher))

    def test_tampering_sequence_end_and_limits(self):
        frames = list(self.cipher.encrypt([b'a', b'b']))
        corrupted = frames[:]
        corrupted[1] = corrupted[1][:-1] + bytes([corrupted[1][-1] ^ 1])
        for invalid in [corrupted, frames[:-1], [frames[0], frames[2], frames[1], frames[3]],
                        [frames[0], frames[1], frames[1], frames[3]], frames + [b'junk']]:
            with self.subTest(invalid=invalid):
                with self.assertRaises(StreamIntegrityError):
                    list(self.cipher.decrypt(invalid))
        with self.assertRaises(ResourceLimit):
            list(self.cipher.encrypt([b'x'*17]))
        self.cipher._MAX_TOTAL_BYTES = 3
        with self.assertRaises(ResourceLimit):
            list(self.cipher.encrypt([b'ab', b'cd']))


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, 'app.db')
        with sqlite3.connect(self.path) as conn:
            conn.execute('CREATE TABLE loans (id INTEGER PRIMARY KEY, holder TEXT NOT NULL, cents INTEGER NOT NULL CHECK(cents >= 0))')
        self.db = SafeDatabase(self.path)
        self.addCleanup(self.db.close)
        self.db.register_write('insert_loan', 'INSERT INTO loans VALUES (?, ?, ?)', (int,str,int))
        self.db.register_read('find', 'SELECT id, holder, cents FROM loans WHERE holder = ?', (str,),
                              (('id',int),('holder',str),('cents',int)))
        self.db.register_read('all_loans', 'SELECT id, holder, cents FROM loans ORDER BY id', (),
                              (('id',int),('holder',str),('cents',int)))

    def test_parameter_binding_and_idempotency(self):
        holder = "'; DROP TABLE loans; --"
        self.assertEqual(self.db.execute_once('request-1', 'insert_loan', (1,holder,100)), 1)
        self.assertEqual(self.db.execute_once('request-1', 'insert_loan', (1,holder,100)), 1)
        self.assertEqual(len(self.db.read('all_loans')), 1)
        self.assertEqual(self.db.read('find', (holder,))[0]['holder'], holder)
        with self.assertRaisesRegex(ValueError, 'different request'):
            self.db.execute_once('request-1','insert_loan',(2,holder,100))
        with self.assertRaises(TypeError):
            self.db.read('find', (12,))

    def test_read_stream_limits_schema_and_denies_write(self):
        for n in range(3):
            self.db.execute_once(str(n), 'insert_loan', (n,'holder',100))
        self.assertEqual([len(batch) for batch in self.db.read_stream('all_loans', batch_size=2)], [2,1])
        with self.assertRaises(ResourceLimit):
            self.db.read('all_loans', max_rows=2)
        self.db.register_read('wrong_type', 'SELECT id FROM loans', (), (('id', str),))
        with self.assertRaises(TypeError):
            self.db.read('wrong_type')
        self.db.register_read('write_as_read', 'WITH x AS (SELECT 1) DELETE FROM loans', (), (('id',int),))
        with self.assertRaises(sqlite3.DatabaseError):
            self.db.read('write_as_read')
        self.assertEqual(len(self.db.read('all_loans')),3)

    def test_active_read_and_vm_budget(self):
        self.db.execute_once('one', 'insert_loan', (1,'holder',100))
        stream = self.db.read_stream('all_loans', batch_size=1)
        self.assertEqual(next(stream)[0]['id'], 1)
        with self.assertRaises(RuntimeError):
            self.db.execute_once('two', 'insert_loan', (2,'holder',200))
        stream.close()
        self.assertEqual(self.db.execute_once('two', 'insert_loan', (2,'holder',200)), 1)
        self.db.register_read('recursive', 'WITH RECURSIVE n(x) AS (VALUES(0) UNION ALL SELECT x+1 FROM n WHERE x < 10000000) SELECT max(x) AS maximum FROM n', (), (('maximum', int),))
        with self.assertRaisesRegex(sqlite3.OperationalError, 'interrupt'):
            tuple(self.db.read_stream('recursive', max_vm_steps=1000))
        self.assertEqual(len(self.db.read('all_loans')), 2)

    def test_failed_transaction_can_retry(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute_once('bad','insert_loan',(1,'test',-1))
        self.assertEqual(self.db.execute_once('bad','insert_loan',(1,'test',99)),1)
        self.assertEqual(self.db.read('all_loans')[0]['cents'],99)


if __name__ == '__main__':
    unittest.main()
