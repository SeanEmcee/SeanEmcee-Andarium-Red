import pathlib
import subprocess
import sys
import tempfile
import unittest
import andarium_offline_donor as m

class ScopeTests(unittest.TestCase):
    def test_missing_roots_not_clean_negative(self):
        with tempfile.TemporaryDirectory() as t:
            p = pathlib.Path(t)
            r = m.scan([p/'missing', p/'another'], p/'out')
            self.assertEqual(r['status'], 'NO_ROOTS_SCANNED')
            self.assertEqual([x['status'] for x in r['roots']], ['MISSING', 'MISSING'])

    def test_empty_existing_root(self):
        with tempfile.TemporaryDirectory() as t:
            p = pathlib.Path(t)
            r = m.scan([p], p/'out')
            self.assertEqual(r['status'], 'EMPTY_SCOPE')
            self.assertEqual(r['roots'][0]['status'], 'EMPTY')

    def test_missing_then_actual_reference(self):
        with tempfile.TemporaryDirectory() as t:
            p = pathlib.Path(t); src = p/'Windows Downloads'; src.mkdir()
            (src/'ipcstat.h').write_bytes(b'#define IPC_STAT 2\n')
            r = m.scan([p/'missing', src, src], p/'out')
            self.assertEqual(r['status'], 'MATCHES_FOUND')
            self.assertEqual([x['status'] for x in r['roots']], ['MISSING', 'SCANNED', 'DUPLICATE'])
            self.assertEqual(r['matches'][0]['oid'], m.REFERENCE)

    def test_scope_limit_exact(self):
        with tempfile.TemporaryDirectory() as t:
            p = pathlib.Path(t); (p/'a').touch(); (p/'b').touch()
            r = m.scan([p], p/'out', max_entries=1)
            self.assertEqual(r['entries_examined'], 1)
            self.assertEqual(r['status'], 'INCOMPLETE')

    def test_symlink_root_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            p = pathlib.Path(t); src = p/'src'; src.mkdir(); (p/'link').symlink_to(src)
            r = m.scan([p/'link'], p/'out')
            self.assertEqual(r['roots'][0]['status'], 'REJECTED_ROOT')
            self.assertEqual(r['status'], 'NO_ROOTS_SCANNED')

    def test_cli_missing_nonzero(self):
        with tempfile.TemporaryDirectory() as t:
            r = subprocess.run([sys.executable, m.__file__, str(pathlib.Path(t)/'missing')], capture_output=True, text=True)
            self.assertEqual(r.returncode, 2)
            self.assertIn('NO_ROOTS_SCANNED', r.stdout)

if __name__ == '__main__':
    unittest.main(verbosity=2)
