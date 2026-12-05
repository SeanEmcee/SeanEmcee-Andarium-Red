"""Actual process supervision and persistent attempt custody, offline only."""
import ctypes
import json
from pathlib import Path
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from modal_gitiles_supervisor import run_once
from modal_gitiles_acquisition import request


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.journal = Path(tmp.name)/'attempt'

    def pairs(self):
        pairs = [socket.socketpair() for _ in range(4)]
        for pair in pairs:
            for s in pair:
                self.addCleanup(s.close)
        return tuple(p[0] for p in pairs), tuple(p[1] for p in pairs)

    def test_actual_controller_rejection_and_no_restart(self):
        clients, peers = self.pairs()
        raw = b'HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\neA=='
        peers[0].sendall(raw)
        peers[0].shutdown(socket.SHUT_WR)
        r = run_once(self.journal, clients, 3)
        self.assertEqual(r['state'], 'rejected')
        self.assertEqual(r['counters']['attempts'], ['commit'])
        self.assertEqual(r['counters']['accepted_bodies'], {'commit': 4})
        self.assertEqual(r['counters']['http_received'], len(raw))
        self.assertEqual(peers[0].recv(4096), request('commit'))
        before = (self.journal/'intent.json').read_bytes()
        new, unused = self.pairs()
        with self.assertRaises(FileExistsError):
            run_once(self.journal, new, 3)
        self.assertEqual((self.journal/'intent.json').read_bytes(), before)
        self.assertEqual(json.loads((self.journal/'result.json').read_text()), r)
        self.assertFalse(r['live_admitted'])

    def test_external_deadline_kills_stopped_worker(self):
        clients, peers = self.pairs()
        actual = subprocess.Popen
        children = []
        def launch(*args, **kwargs):
            p = actual(*args, **kwargs)
            children.append(p)
            os.kill(p.pid, signal.SIGSTOP)
            return p
        start = time.monotonic()
        with patch('modal_gitiles_supervisor.subprocess.Popen', side_effect=launch):
            r = run_once(self.journal, clients, .25)
        self.assertEqual(r['state'], 'deadline')
        self.assertIsNone(r['counters'])
        self.assertEqual(children[0].returncode, -signal.SIGKILL)
        self.assertLess(time.monotonic()-start, 2)
        self.assertTrue((self.journal/'intent.json').exists())

    def test_actual_parent_death_closes_worker_and_consumes_attempt(self):
        # Adopt the orphan solely to reap the actual child in this test.
        libc = ctypes.CDLL(None, use_errno=True)
        prior = ctypes.c_int()
        self.assertEqual(libc.prctl(37, ctypes.byref(prior), 0, 0, 0), 0)
        self.assertEqual(libc.prctl(36, 1, 0, 0, 0), 0)
        self.addCleanup(libc.prctl, 36, prior.value, 0, 0, 0)
        clients, peers = self.pairs()
        fds = tuple(s.fileno() for s in clients)
        code = ('import socket,sys; from modal_gitiles_supervisor import run_once; '
                'run_once(sys.argv[1], [socket.socket(fileno=int(x)) for x in sys.argv[2:]], 5)')
        p = subprocess.Popen([sys.executable, '-B', '-c', code, str(self.journal), *map(str,fds)],
                             pass_fds=fds, cwd=Path(__file__).parent)
        self.addCleanup(p.wait)
        self.addCleanup(lambda: p.kill() if p.poll() is None else None)
        for s in clients:
            s.close()
        peers[0].settimeout(2)
        self.assertEqual(peers[0].recv(4096), request('commit'))
        p.kill(); p.wait(timeout=2)
        self.assertEqual(peers[0].recv(1), b'')
        # The restricted /proc view does not expose the child's PID.
        # The subreaper receives the only orphan; wait for its actual status.
        child, status = os.waitpid(-1, 0)
        self.assertGreater(child, 0)
        self.assertEqual(status, signal.SIGKILL)
        self.assertTrue((self.journal/'intent.json').exists())
        self.assertFalse((self.journal/'result.json').exists())
        new, unused = self.pairs()
        with self.assertRaises(FileExistsError):
            run_once(self.journal, new, 3)

    def test_failed_launch_consumes_attempt(self):
        clients, peers = self.pairs()
        with patch('modal_gitiles_supervisor.subprocess.Popen', side_effect=OSError('fixture')):
            r = run_once(self.journal, clients, 3)
        self.assertEqual(r['state'], 'incomplete')
        self.assertIsNone(r['counters'])
        new, unused = self.pairs()
        with self.assertRaises(FileExistsError):
            run_once(self.journal, new, 3)

    def test_existing_incomplete_directory_not_reopened(self):
        self.journal.mkdir()
        clients, peers = self.pairs()
        with self.assertRaises(FileExistsError):
            run_once(self.journal, clients, 3)
        self.assertEqual(list(self.journal.iterdir()), [])

    def test_external_and_duplicate_sockets_rejected_before_consumption(self):
        clients, peers = self.pairs()
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as external:
            with self.assertRaisesRegex(ValueError, 'offline fixture'):
                run_once(self.journal, (*clients[:3], external), 3)
        duplicate = clients[0].dup()
        self.addCleanup(duplicate.close)
        with self.assertRaisesRegex(ValueError, 'duplicate fixture'):
            run_once(self.journal, (*clients[:3], duplicate), 3)
        self.assertFalse(self.journal.exists())


if __name__ == '__main__':
    unittest.main()
