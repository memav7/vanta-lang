"""VPK1 packing is byte-for-byte stable while transient buffers are reduced."""
from array import array
import random
import struct
import unittest
from unittest.mock import patch
import zlib

from vanta import data


def reference_frame(values):
    lo, hi = min(values, default=0), max(values, default=0)
    for width, fmt in ((1, "b"), (2, "h"), (4, "i"), (8, "q")):
        if -(1 << (8 * width - 1)) <= lo and hi < (1 << (8 * width - 1)):
            payload = struct.pack("<" + str(len(values)) + fmt, *values)
            prefix = struct.pack("<4sBBHI", b"VPK1", width, 0, 0, len(values))
            return prefix + struct.pack("<I", zlib.crc32(payload, zlib.crc32(prefix))) + payload
    raise ValueError("not int64")


class PackedMemoryTests(unittest.TestCase):
    def test_input_shapes_wire_and_immutable_owner(self):
        rng = random.Random(319)
        fixtures = [[], [-128, 0, 127], [-129, 128], [-32768, 32767],
                    [-32769, 32768], [-(1 << 31), (1 << 31) - 1],
                    [-(1 << 31) - 1, 1 << 31], [-(1 << 63), (1 << 63) - 1],
                    [rng.randrange(-1000, 1000) for _ in range(500)]]
        for values in fixtures:
            expected = reference_frame(values)
            for source in (values, tuple(values), iter(values), array("q", values)):
                with self.subTest(values=values[:5], source=type(source)):
                    packed = data.PackedInts.from_values(source)
                    wire = packed.to_wire()
                    self.assertEqual(wire, expected)
                    self.assertEqual(packed.materialize(), values)
                    self.assertTrue(packed.payload.readonly)
                    self.assertIs(data.PackedInts.from_wire(wire).to_wire(), wire)

    def test_iterable_has_one_pass_and_no_caller_mutation(self):
        original = array("q", [1 << 50, -(1 << 50)])

        class OneShot:
            used = False

            def __iter__(self):
                if self.used:
                    raise AssertionError("iterable was traversed more than once")
                self.used = True
                yield from original

        packed = data.PackedInts.from_values(OneShot())
        wire = packed.to_wire()
        original[0] = 0
        self.assertEqual(packed.materialize(), [1 << 50, -(1 << 50)])
        self.assertEqual(wire, reference_frame([1 << 50, -(1 << 50)]))
        # A mutable caller-owned array is staging input, never the frame owner.
        owned = array("q", [1 << 50, -(1 << 50)])
        packed = data.PackedInts.from_values(owned)
        self.assertEqual(list(owned), [1 << 50, -(1 << 50)])
        owned[0] = 1
        self.assertEqual(packed[0], 1 << 50)

    def test_validation_and_count_limit_preserved(self):
        for invalid in ([True], [1.0], [1 << 63], [-(1 << 63) - 1]):
            for source in (invalid, iter(invalid)):
                with self.assertRaises(data.DataError):
                    data.PackedInts.from_values(source)
        with patch.object(data, "MAX_COUNT", 3):
            self.assertEqual(data.PackedInts.from_values(iter(range(3))).count, 3)
            for source in ([0, 1, 2, 3], iter(range(4))):
                with self.assertRaises(data.DataError):
                    data.PackedInts.from_values(source)
        wire = bytearray(data.PackedInts.from_values(iter([1 << 40])).to_wire())
        wire[-1] ^= 1
        with self.assertRaises(data.DataError):
            data.PackedInts.from_wire(bytes(wire))
