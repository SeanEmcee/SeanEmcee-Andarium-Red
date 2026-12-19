"""Exercise the actual guest verifier with the complete reviewed source bundle."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import andarium_v5_stage as stage
import modal_compact_execution as protocol


class Stage(unittest.TestCase):
    def exercise(self, mode):
        files = protocol.source_bundle(Path(__file__).parent)
        with tempfile.TemporaryDirectory() as td:
            scratch = Path(td).resolve()
            guest = scratch / 'guest'
            guest.mkdir()
            calls = []
            end = time.monotonic() + 10
            def copy(src, dest):
                calls.append('upload')
                shutil.copyfile(src, dest)
                if mode == 'corrupt':
                    with open(dest, 'r+b') as f:
                        f.write(b'!')
            def command(sb, argv, deadline, cap):
                calls.append('verify')
                self.assertEqual(deadline, end)
                value = subprocess.check_output(argv, text=True, timeout=end-time.monotonic(),
                                                stderr=subprocess.PIPE)
                self.assertLess(len(value), cap)
                return 'wrong' if mode == 'receipt' else value
            sb = SimpleNamespace(filesystem=SimpleNamespace(copy_from_local=copy))
            with patch.object(stage, 'TOOLS', guest):
                if mode == 'existing':
                    (guest/protocol.NAMES[0]).write_bytes(b'old')
                if mode in ('existing', 'corrupt'):
                    with self.assertRaises(subprocess.CalledProcessError):
                        stage.stage(sb, files, scratch, end, command)
                    if mode == 'existing':
                        self.assertEqual((guest/protocol.NAMES[0]).read_bytes(), b'old')
                    else:
                        self.assertEqual(len(list(guest.iterdir())), 1)
                elif mode == 'receipt':
                    with self.assertRaises(ValueError):
                        stage.stage(sb, files, scratch, end, command)
                else:
                    stage.stage(sb, files, scratch, end, command)
                    self.assertEqual({p.name:p.read_bytes() for p in guest.iterdir()}, files)
                    print('STAGING_PASS', len(files), sum(map(len,files.values())), calls)
            self.assertEqual(calls, ['upload', 'verify'])

    def test_guest_staging(self):
        for mode in ('complete', 'existing', 'corrupt', 'receipt'):
            with self.subTest(mode=mode):
                self.exercise(mode)


if __name__ == '__main__':
    unittest.main()
