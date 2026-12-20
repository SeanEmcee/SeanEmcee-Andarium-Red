"""Offline regression checks for V5 failure evidence. No cloud access."""
from contextlib import redirect_stdout
from io import StringIO
import re
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock

from modal_v5_compile import report_compiler_exit, wait_compiler
from modal_v5_export import remember_failure, summary


class Deadlines(unittest.TestCase):
    def test_actual_subprocesses(self):
        for args, limit, error, label in [
            (['import time;time.sleep(5)'], 0.1, subprocess.TimeoutExpired, 'BUILD_TIMEOUT'),
            (['raise SystemExit(3)'], 10, subprocess.CalledProcessError, 'BUILD_EXIT'),
        ]:
            buf = StringIO()
            with self.assertRaises(error), redirect_stdout(buf), report_compiler_exit():
                subprocess.run([sys.executable, '-c', *args], check=True, timeout=limit)
            self.assertEqual(buf.getvalue(), 'V5_CUTOFF ' + label + '\n')

    def test_parent(self):
        for status, label in [(1, 'CHILD_EXIT'), (-9, 'CHILD_SIGNAL')]:
            proc, buf = Mock(), StringIO()
            proc.wait.return_value = status
            with self.assertRaises(ValueError), redirect_stdout(buf):
                wait_compiler(proc, time.monotonic() + 5)
            self.assertEqual(buf.getvalue(), 'V5_CUTOFF ' + label + '\n')
        proc, buf = Mock(), StringIO()
        proc.wait.side_effect = subprocess.TimeoutExpired('private', 1)
        with self.assertRaises(subprocess.TimeoutExpired), redirect_stdout(buf):
            wait_compiler(proc, time.monotonic() + 1)
        self.assertEqual(buf.getvalue(), 'V5_CUTOFF PARENT_TIMEOUT\n')
        proc.wait.side_effect = None
        proc.wait.return_value = 0
        buf = StringIO()
        with redirect_stdout(buf), report_compiler_exit():
            wait_compiler(proc, time.monotonic() + 1)
        self.assertEqual(buf.getvalue(), '')

    def test_summary(self):
        findings = {}
        for line in ['V5_CUTOFF BUILD_TIMEOUT private', 'V5_CUTOFF UNKNOWN',
                     'V5_CUTOFF BUILD_TIMEOUT', 'V5_CUTOFF CHILD_EXIT',
                     'subprocess.TimeoutExpired: private path'] * 200:
            remember_failure(findings, line)
        events = ['NINJA 116279 226728'] * 120
        diagnostics = ['V5_NETWORK INSIDE PASS 1'] * 16
        result = summary(events, diagnostics, findings, True)
        self.assertLessEqual(len(result), 66)
        self.assertLess(len(('\n'.join(result)+'\n').encode()), 8192)
        last = [s for s in result[-50:] if re.fullmatch(r'[A-Za-z0-9_ .]{1,116}', s)]
        self.assertEqual(last[-3:], ['V5_CUTOFF BUILD_TIMEOUT', 'V5_CUTOFF CHILD_EXIT',
                                     'V5_SUBPROCESS_TIMEOUT'])
        self.assertNotIn('private', str(result))
        self.assertEqual(summary(events, diagnostics, findings, False), events[-50:] + diagnostics)


if __name__ == '__main__':
    unittest.main()
