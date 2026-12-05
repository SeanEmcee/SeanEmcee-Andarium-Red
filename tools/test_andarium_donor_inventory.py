import hashlib
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
import andarium_offline_donor as m

HERE = Path(__file__).resolve().parent
RECEIPT = HERE / 'retained-largest-object-paths.json'
if not RECEIPT.exists():
    RECEIPT = HERE.parent / 'docs' / 'retained-largest-object-paths.json'
TARGET = '0722cffe32712d284ddd3e04dcb1d34381f20fda'
OTHER = '11108d7f9151488a86f4aa3f3893719934c6f7e6'
LARGEST = '455d72b66df137b614748accd2e7af0f2ea797df'
RAW = b'#define IPC_STAT 2\n'

class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.pins = m.load_inventory(RECEIPT)

    def test_authentic_full_pinned_subset(self):
        self.assertEqual(len(self.pins), 51)
        self.assertEqual(sum(v[0] for v in self.pins.values()), 834103437)
        self.assertEqual(self.pins[TARGET], (5705248, ('runextractor',)))
        self.assertEqual(self.pins[OTHER], (5758361, ('runextractor',)))
        self.assertEqual(sum(v[0] > m.MAX_READ for v in self.pins.values()), 4)

    def test_mutated_receipt_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t)/'receipt'; raw = RECEIPT.read_bytes()
            p.write_bytes(bytes([raw[0]^1])+raw[1:])
            with self.assertRaises(ValueError):
                m.load_inventory(p)

    def test_additional_real_identity_size_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t); (p/'runextractor').write_bytes(b'\0'*5758361)
            r = m.scan([p], p/'out', pins=self.pins)
            self.assertEqual(r['candidate_files'], 1)
            self.assertEqual(r['reserved_read_bytes'], 5758361)
            self.assertEqual(r['matches'], [])

    def test_renamed_candidate_opt_in(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t); (p/'renamed.bin').write_bytes(b'\0'*5705248)
            self.assertEqual(m.scan([p], p/'out', pins=self.pins)['candidate_files'], 0)
            r = m.scan([p], p/'out', pins=self.pins, match_size=True)
            self.assertEqual(r['candidate_files'], 1)
            self.assertEqual(r['reserved_read_bytes'], 5705248)
            self.assertEqual(r['matches'], [])

    def test_large_deferred_preserves_small_recovery(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t); big = p/'big'; big.mkdir(); small = p/'small'; small.mkdir()
            with (big/'ktfmt.jar').open('wb') as f:
                f.truncate(self.pins[LARGEST][0])
            (small/'ipcstat.h').write_bytes(RAW)
            r = m.scan([big, small], p/'out', pins=self.pins)
            self.assertEqual(r['status'], 'INCOMPLETE')
            self.assertIn(LARGEST, r['deferred_candidates'])
            self.assertEqual(len(r['pins_larger_than_reservation']), 4)
            self.assertEqual(r['reserved_read_bytes'], 19)
            self.assertEqual(r['matches'][0]['oid'], m.REFERENCE)

    def test_real_git_inventory_and_no_absent_byte_charge(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t); subprocess.run(['git','init','-q',str(p)], check=True)
            subprocess.run(['git','-C',str(p),'hash-object','-w','--stdin'],input=RAW,check=True,capture_output=True)
            self.assertEqual(m.git_inventory(p/'.git', self.pins, time.monotonic()+8), [m.REFERENCE])
            r = m.scan([p], p/'out', pins=self.pins, probe_git=True)
            self.assertEqual(r['git_inventory_attempts'], 1)
            self.assertEqual(r['git_probe_attempts'], 1)
            self.assertEqual(r['git_metadata_present'], [m.REFERENCE])
            self.assertEqual(r['reserved_read_bytes'], 19)
            self.assertEqual(r['matches'][0]['sha256'], hashlib.sha256(RAW).hexdigest())

    def test_invalid_git_store_not_reported_as_absence(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t); (p/'.git').mkdir()
            r = m.scan([p], p/'out', pins=self.pins, probe_git=True)
            self.assertEqual(r['status'], 'INCOMPLETE')
            self.assertEqual(r['errors'], 1)
            self.assertEqual(r['git_probe_attempts'], 0)
            self.assertEqual(r['reserved_read_bytes'], 0)

    def test_reservation_cannot_be_increased(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t)
            with self.assertRaises(ValueError):
                m.scan([p], p/'out', pins=self.pins, max_read=m.MAX_READ+1)

if __name__ == '__main__':
    unittest.main(verbosity=2)
