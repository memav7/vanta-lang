"""Bounded wire framing and fully verified buffering for host AEAD streams.

Use TLS for network transport; this layer does not implement a socket, KMS,
persistent replay cache or protocol negotiation. It preserves the existing
AEADStream authenticated header, sequence and end-of-stream semantics while
adding explicit unsigned network-order lengths for fragmented transports.
"""
from __future__ import annotations

from contextlib import contextmanager
from struct import Struct
import tempfile
from typing import Iterable, Iterator

from .compute import AEADStream, ResourceLimit, StreamIntegrityError

_LENGTH = Struct('>I')
_EOF = object()
# The inherited AEAD frame cap excludes framing bytes.
_HEADER_SIZE = len(AEADStream._MAGIC) + AEADStream._SALT_SIZE


def _bounded(value: int, minimum: int, maximum: int, name: str) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ResourceLimit(f'{name} outside supported bounds')
    return value


class AEADWireStream:
    """Incremental authenticated record framing, with pull-driven backpressure.

    Each wire frame is a four-byte big-endian unsigned length followed by the
    existing AEADStream frame. Lengths are checked before allocation. Incoming
    chunks must be nonempty bytes and at most max_chunk_bytes (caller controls
    transport read sizes). A verified end and EOF are mandatory; there is no
    implicit concatenation of separate streams. Each direction has a separate
    stream ID. Always select a session/transaction context out of band.

    decode() yields individually authenticated records before final validation.
    For all-or-nothing release, use open_verified(), which writes to a bounded
    memory or temporary-file spool and exposes records only after authenticated
    end + EOF. The spool is not a durable transaction or secure-erase store.
    """

    def __init__(self, key: bytes, *, max_record_bytes: int = 1_048_576,
                 max_chunk_bytes: int = 16_777_220,
                 max_plaintext_bytes: int = 64 * 1024 * 1024,
                 max_records: int = 65_536):
        self._record_limit = _bounded(max_record_bytes, 1, 16 * 1024 * 1024, 'record limit')
        self._chunk_limit = _bounded(max_chunk_bytes, 1, 32 * 1024 * 1024, 'transport chunk limit')
        self._total_limit = _bounded(max_plaintext_bytes, 1, AEADStream._MAX_TOTAL_BYTES, 'payload limit')
        self._records_limit = _bounded(max_records, 1, AEADStream._MAX_RECORDS, 'record count limit')
        self._aead = AEADStream(key, max_record_bytes=self._record_limit)

    def __repr__(self):
        return '<AEADWireStream key=[REDACTED]>'

    def _limited_records(self, records: Iterable[bytes]) -> Iterator[bytes]:
        count = total = 0
        for record in records:
            if type(record) is not bytes:
                raise StreamIntegrityError('stream records must be bytes')
            count += 1
            total += len(record)
            if count > self._records_limit or total > self._total_limit or len(record) > self._record_limit:
                raise ResourceLimit('wire stream record/count/total limit exceeded')
            yield record

    def encode(self, records: Iterable[bytes], *, context: bytes = b'') -> Iterator[bytes]:
        # Return bounded transport chunks even if the configured transport chunk
        # size is smaller than a frame. No producer races ahead of its consumer.
        for frame in self._aead.encrypt(self._limited_records(records), context=context):
            wire = _LENGTH.pack(len(frame)) + frame
            for offset in range(0, len(wire), self._chunk_limit):
                yield wire[offset:offset + self._chunk_limit]

    def _frames(self, chunks: Iterable[bytes]) -> Iterator[bytes]:
        iterator = iter(chunks)
        chunk = memoryview(b'')
        offset = 0

        def take(n: int, *, eof: bool = False) -> bytes | None:
            nonlocal chunk, offset
            # Allocate at most n bytes, a length prefix or a validated frame.
            out = bytearray()
            while len(out) < n:
                if offset == len(chunk):
                    raw = next(iterator, _EOF)
                    if raw is _EOF:
                        if eof and not out:
                            return None
                        raise StreamIntegrityError('truncated wire stream')
                    if type(raw) is not bytes or not raw or len(raw) > self._chunk_limit:
                        raise StreamIntegrityError('invalid transport chunk type or size')
                    chunk = memoryview(raw)
                    offset = 0
                amount = min(n - len(out), len(chunk) - offset)
                out.extend(chunk[offset:offset + amount])
                offset += amount
            return bytes(out)

        frame_index = 0
        while True:
            length_bytes = take(_LENGTH.size, eof=True)
            if length_bytes is None:
                return
            size = _LENGTH.unpack(length_bytes)[0]
            if frame_index == 0:
                if size != _HEADER_SIZE:
                    raise StreamIntegrityError('invalid wire header length')
            elif not 17 <= size <= self._record_limit + 17:
                raise StreamIntegrityError('invalid wire frame length')
            # Header + configured maximum data records + authenticated end.
            if frame_index >= self._records_limit + 2:
                raise ResourceLimit('wire stream frame count exceeded')
            frame = take(size)
            frame_index += 1
            yield frame

    def decode(self, chunks: Iterable[bytes], *, context: bytes = b'') -> Iterator[bytes]:
        yield from self._limited_records(self._aead.decrypt(self._frames(chunks), context=context))

    @contextmanager
    def open_verified(self, chunks: Iterable[bytes], *, context: bytes = b'',
                      memory_threshold: int = 1_048_576):
        """Stage plaintext, verify final record and EOF, then yield its record iterator.

        The temporary spool contains plaintext, so supply a deployment
        temporary directory on an approved protected/encrypted volume if
        the memory threshold may be exceeded. Its logical length is bounded
        by max_plaintext_bytes plus 4 bytes per record. The iterator must be
        consumed only within this context; it is single-use.
        """
        _bounded(memory_threshold, 1, 16 * 1024 * 1024, 'spool memory threshold')
        with tempfile.SpooledTemporaryFile(max_size=memory_threshold, mode='w+b') as spool:
            for record in self.decode(chunks, context=context):
                spool.write(_LENGTH.pack(len(record)))
                spool.write(record)
            spool.seek(0)

            def records():
                while True:
                    prefix = spool.read(_LENGTH.size)
                    if not prefix:
                        return
                    if len(prefix) != _LENGTH.size:
                        raise StreamIntegrityError('invalid verified spool')
                    n = _LENGTH.unpack(prefix)[0]
                    item = spool.read(n)
                    if len(item) != n:
                        raise StreamIntegrityError('invalid verified spool')
                    yield item

            yield records()
