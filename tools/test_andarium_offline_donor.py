import pathlib
import subprocess
import tempfile
import unittest
import andarium_offline_donor as m

class Tests(unittest.TestCase):
    def test_real_reference_and_readback(self):
        with tempfile.TemporaryDirectory() as t:
            p = pathlib.Path(t); src = p/'src'; src.mkdir()
            (src/'ipcstat.h').write_bytes(b'#define IPC_STAT 2\n'); out = p/'out'
            x = m.scan([src], out)
            self.assertEqual(x['matches'][0]['oid'], m.REFERENCE)
            self.assertEqual(x['matches'][0]['state'], 'NEW')
            self.assertEqual(m.scan([src], out)['matches'][0]['state'], 'ALREADY_RETAINED')
            self.assertEqual(subprocess.check_output(['git','hash-object',str(out/m.REFERENCE)]).decode().strip(), m.REFERENCE)

    def test_same_size_missing_object_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            p = pathlib.Path(t); (p/'runextractor').write_bytes(b'\0'*5705248)
            self.assertEqual(m.scan([p], p/'out')['matches'], [])
            self.assertFalse((p/'out').exists())

    def test_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            p = pathlib.Path(t); s = p/'src'; s.mkdir()
            (p/'ref').write_bytes(b'#define IPC_STAT 2\n'); (s/'ipcstat.h').symlink_to(p/'ref')
            self.assertEqual(m.scan([s], p/'out')['matches'], [])

    def test_no_overwrite(self):
        with tempfile.TemporaryDirectory() as t:
            p = pathlib.Path(t); o = p/'out'; o.mkdir(); (o/m.REFERENCE).write_bytes(b'x'*19)
            s = p/'src'; s.mkdir(); (s/'ipcstat.h').write_bytes(b'#define IPC_STAT 2\n')
            self.assertEqual(m.scan([s], o)['matches'], [])
            self.assertEqual((o/m.REFERENCE).read_bytes(), b'x'*19)

    def test_budget(self):
        with tempfile.TemporaryDirectory() as t:
            p = pathlib.Path(t); (p/'ipcstat.h').write_bytes(b'#define IPC_STAT 2\n')
            x = m.scan([p], p/'out', max_read=18)
            self.assertTrue(x['scan_limited']); self.assertEqual(x['reserved_read_bytes'], 0)

    def test_offline_git_probe(self):
        with tempfile.TemporaryDirectory() as t:
            p = pathlib.Path(t); subprocess.run(['git','init','-q',str(p)], check=True)
            subprocess.run(['git','-C',str(p),'hash-object','-w','--stdin'], input=b'#define IPC_STAT 2\n', check=True, capture_output=True)
            x = m.scan([p], p/'out', probe_git=True)
            self.assertGreater(x['git_probe_attempts'], 0)
            self.assertEqual(x['matches'][0]['oid'], m.REFERENCE)
            self.assertEqual(x['public_transfer'], 'LOCKED')

if __name__ == '__main__':
    unittest.main(verbosity=2)
