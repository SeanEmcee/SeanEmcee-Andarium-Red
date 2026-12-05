import pathlib
import stat
import tempfile
import unittest
import zipfile

import andarium_zip_donor as m

HERE = pathlib.Path(__file__).resolve().parent
RECEIPT = HERE/'andarium-retained-inventory-v3.json'
if not RECEIPT.exists():
    RECEIPT = HERE.parent/'docs'/'retained-largest-object-paths.json'
RAW = b'#define IPC_STAT 2\n'


class ZipTests(unittest.TestCase):
    def test_real_reference_stored_and_deflated(self):
        for compression in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            with tempfile.TemporaryDirectory() as t:
                p = pathlib.Path(t); z = p/'donor.zip'
                with zipfile.ZipFile(z, 'w', compression=compression) as f:
                    f.writestr('sysroots/include/ipcstat.h', RAW)
                r = m.scan([z], RECEIPT, p/'out')
                self.assertEqual(r['status'], 'MATCHES_FOUND', r)
                self.assertEqual(r['matches'][0]['oid'], m.donor.REFERENCE)
                self.assertEqual((p/'out'/m.donor.REFERENCE).read_bytes(), RAW)
                self.assertEqual(r['candidate_read_reserved'], 19)
                self.assertEqual(m.scan([z], RECEIPT, p/'out')['matches'][0]['state'], 'ALREADY_RETAINED')

    def test_same_size_false_object(self):
        with tempfile.TemporaryDirectory() as t:
            p = pathlib.Path(t); z = p/'donor.zip'
            with zipfile.ZipFile(z, 'w', compression=zipfile.ZIP_DEFLATED) as f:
                f.writestr('renamed', b'x'*5705248)
            r = m.scan([z], RECEIPT, p/'out')
            self.assertEqual(r['status'], 'NO_MATCHES_IN_SCANNED_ARCHIVES', r)
            self.assertEqual(r['candidate_read_reserved'], 5705248)
            self.assertFalse((p/'out').exists())

    def test_combined_budget_rejection(self):
        with tempfile.TemporaryDirectory() as t:
            p = pathlib.Path(t); z = p/'donor.zip'
            with zipfile.ZipFile(z, 'w', compression=zipfile.ZIP_DEFLATED) as f:
                f.writestr('runextractor', b'x'*5705248)
            r = m.scan([z], RECEIPT, p/'out', limit=65536)
            self.assertEqual(r['status'], 'INCOMPLETE')
            self.assertLessEqual(r['archive_read_reserved']+r['candidate_read_reserved'], 65536)
            self.assertEqual(r['candidate_read_reserved'], 0)

    def test_unsafe_members_not_extracted(self):
        with tempfile.TemporaryDirectory() as t:
            p = pathlib.Path(t); z = p/'donor.zip'
            with zipfile.ZipFile(z, 'w') as f:
                f.writestr('../ipcstat.h', RAW)
                member = zipfile.ZipInfo('link/ipcstat.h')
                member.create_system = 3; member.external_attr = (stat.S_IFLNK | 0o777) << 16
                f.writestr(member, RAW)
            r = m.scan([z], RECEIPT, p/'out')
            self.assertEqual(r['matches'], [])
            self.assertEqual(r['candidate_read_reserved'], 0)
            self.assertFalse((p/'out').exists())

    def test_corrupt_archive_and_symlink(self):
        with tempfile.TemporaryDirectory() as t:
            p = pathlib.Path(t); z = p/'donor.zip'; z.write_bytes(b'not zip')
            link = p/'link.zip'; link.symlink_to(z)
            r = m.scan([z, link], RECEIPT, p/'out')
            self.assertEqual(r['status'], 'INCOMPLETE')
            self.assertEqual([x['status'] for x in r['archives']], ['INCOMPLETE']*2)

    def test_directory_count_cap(self):
        with tempfile.TemporaryDirectory() as t:
            p = pathlib.Path(t); z = p/'donor.zip'
            with zipfile.ZipFile(z, 'w') as f:
                for i in range(m.MAX_MEMBERS+1):
                    f.writestr(str(i), b'')
            r = m.scan([z], RECEIPT, p/'out')
            self.assertEqual(r['status'], 'INCOMPLETE')
            self.assertEqual(r['candidate_read_reserved'], 0)

    def test_large_unrelated_member_not_read(self):
        with tempfile.TemporaryDirectory() as t:
            p = pathlib.Path(t); z = p/'donor.zip'
            with zipfile.ZipFile(z, 'w') as f:
                f.writestr('unrelated.dat', b'x'*(33*1024**2))
                f.writestr('ipcstat.h', RAW)
            r = m.scan([z], RECEIPT, p/'out')
            self.assertEqual(r['status'], 'MATCHES_FOUND', r)
            self.assertLess(r['archive_read_reserved'], 200000)
            self.assertEqual(r['candidate_read_reserved'], 19)

    def test_scope_and_cap_cannot_expand(self):
        with self.assertRaises(ValueError):
            m.scan([], RECEIPT, pathlib.Path('/unused'))
        with self.assertRaises(ValueError):
            m.Budget(m.donor.MAX_READ+1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
