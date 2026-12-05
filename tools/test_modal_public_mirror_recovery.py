"""Real retained reference bytes; no provider or remote traffic in this test."""
import hashlib
from pathlib import Path
import subprocess
import sys
import unittest
import modal_public_mirror_recovery as r

RAW = Path(sys.argv.pop(1)).read_bytes()
RECEIPT = Path(sys.argv.pop(1)).read_bytes()
SMALLEST = '0722cffe32712d284ddd3e04dcb1d34381f20fda'
SECOND = '11108d7f9151488a86f4aa3f3893719934c6f7e6'


class RecoveredObject(unittest.TestCase):
    def test_exact_reference(self):
        self.assertEqual(r.verify(r.TARGET, 19, RAW), r.TARGET_SHA)
        self.assertEqual(hashlib.sha256(RAW).hexdigest(), r.TARGET_SHA)
        self.assertEqual(subprocess.check_output(['git', 'hash-object', '--stdin'], input=RAW).strip().decode(), r.TARGET)

    def test_wrong_length(self):
        with self.assertRaises(ValueError):
            r.verify(r.TARGET, 19, RAW + b'x')

    def test_same_length_mutation(self):
        with self.assertRaises(ValueError):
            r.verify(r.TARGET, 19, bytes([RAW[0] ^ 1]) + RAW[1:])

    def test_unsealed_inventory_denied(self):
        with self.assertRaises(ValueError):
            r.plan(b'[]', [r.TARGET], cap=19)

    def test_real_partial_inventory(self):
        pins = r.pinned_subset(RECEIPT)
        self.assertEqual(len(pins), 51)
        self.assertEqual(sum(pins.values()), 834103437)
        self.assertEqual(pins[r.TARGET], 19)
        self.assertEqual(pins[SMALLEST], 5705248)

    def test_exact_batch_boundary(self):
        self.assertEqual(r.plan(RECEIPT, [r.TARGET, SMALLEST], cap=5705267),
                         [(r.TARGET, 19), (SMALLEST, 5705248)])
        with self.assertRaises(ValueError):
            r.plan(RECEIPT, [r.TARGET, SMALLEST], cap=5705266)

    def test_excess_actual_objects_denied(self):
        with self.assertRaises(ValueError):
            r.plan(RECEIPT, [SMALLEST, SECOND], cap=r.BATCH_CAP)
        with self.assertRaises(ValueError):
            r.plan(RECEIPT, ['455d72b66df137b614748accd2e7af0f2ea797df'], cap=r.BATCH_CAP)

    def test_duplicate_and_unpinned_denied(self):
        for ids in ([r.TARGET, r.TARGET], ['0' * 40]):
            with self.assertRaises(ValueError):
                r.plan(RECEIPT, ids, cap=r.BATCH_CAP)

    def test_expired_deadline_denied_before_transport(self):
        from time import monotonic
        with self.assertRaises(ValueError):
            r.acquire(RECEIPT, [r.TARGET], cap=19, deadline=monotonic() - 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
