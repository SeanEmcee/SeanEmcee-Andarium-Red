"""Loopback TLS transport qualification; never public or Modal admission.

Use the real curl subprocess and authenticated historical reference. Only the
server URL and trust anchor are substituted for this isolated local test.
"""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import threading
from time import monotonic, sleep
import unittest
from unittest.mock import patch

import modal_public_mirror_recovery as r

RAW = Path(sys.argv.pop(1)).read_bytes()
RECEIPT = Path(sys.argv.pop(1)).read_bytes()
LARGE = '0722cffe32712d284ddd3e04dcb1d34381f20fda'
LARGE_SIZE = 5705248
RUN = subprocess.run


class Transport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        r.verify(r.TARGET, 19, RAW)
        assert r.pinned_subset(RECEIPT)[LARGE] == LARGE_SIZE
        cls.tmp = tempfile.TemporaryDirectory(prefix='andarium-test-tls-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.cert = Path(cls.tmp.name) / 'cert.pem'
        key = Path(cls.tmp.name) / 'key.pem'
        RUN(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
             '-subj', '/CN=localhost', '-addext', 'subjectAltName=IP:127.0.0.1',
             '-days', '1', '-keyout', str(key), '-out', str(cls.cert)],
            capture_output=True, check=True, timeout=10)
        cls.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        cls.tls.load_cert_chain(cls.cert, key)

    @contextmanager
    def endpoint(self, mode):
        requests = []
        invocations = []
        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'
            def log_message(self, *args):
                pass
            def do_GET(self):
                requests.append(self.path)
                try:
                    if mode == 'redirect':
                        self.send_response(302)
                        self.send_header('Location', '/unexpected')
                        self.send_header('Content-Length', '0')
                        self.end_headers()
                    elif mode == 'unavailable':
                        self.send_response(503)
                        self.send_header('Retry-After', '0')
                        self.send_header('Content-Length', '0')
                        self.end_headers()
                    elif mode == 'deadline':
                        sleep(0.8)
                        self.send_response(200)
                        self.send_header('Content-Length', str(len(RAW)))
                        self.end_headers()
                        self.wfile.write(RAW)
                    elif mode == 'chunked-overage':
                        self.send_response(200)
                        self.send_header('Transfer-Encoding', 'chunked')
                        self.end_headers()
                        self.wfile.write(b'13\r\n' + RAW + b'\r\n1\r\nx\r\n0\r\n\r\n')
                    else:
                        data = {'exact': RAW, 'declared-overage': RAW + b'x',
                                'short': RAW[:-1], 'mutated': b'x' + RAW[1:],
                                'large-bad': b'\0' * LARGE_SIZE,
                                'large-overage': b'\0' * (LARGE_SIZE + 1)}[mode]
                        self.send_response(200)
                        self.send_header('Content-Length', str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError, ssl.SSLError):
                    pass  # Expected when the client rejects or times out.
                self.close_connection = True
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.daemon_threads = True
        server.socket = self.tls.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
        thread.start()
        url = 'https://127.0.0.1:' + str(server.server_port) + '/objects/'
        def instrument(args, **kwargs):
            assert args[0:2] == ['curl', '--disable']
            assert args[-1].startswith(url)
            assert kwargs['env'] == {'PATH': '/usr/bin:/bin', 'LANG': 'C'}
            output = Path(args[args.index('--output') + 1])
            row = {'cap': int(args[args.index('--max-filesize') + 1]), 'path': str(output)}
            invocations.append(row)
            try:
                result = RUN(args[:2] + ['--cacert', str(self.cert)] + args[2:], **kwargs)
                row['returncode'] = result.returncode
                return result
            except subprocess.CalledProcessError as exc:
                row['returncode'] = exc.returncode
                raise
            finally:
                row['written'] = output.stat().st_size if output.exists() else 0
        try:
            with patch.object(r, 'MIRROR', url), patch.object(r.subprocess, 'run', instrument):
                yield requests, invocations
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def exercise(self, mode, exc=None, oid=None, size=19, seconds=3):
        oid = oid or r.TARGET
        with self.endpoint(mode) as (requests, calls):
            if exc is None:
                self.assertEqual(r.acquire(RECEIPT, [oid], cap=size, deadline=monotonic()+seconds), {oid: RAW})
            else:
                with self.assertRaises(exc):
                    r.acquire(RECEIPT, [oid], cap=size, deadline=monotonic()+seconds)
            self.assertEqual(requests, ['/objects/' + oid])
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]['cap'], size)
            self.assertLessEqual(calls[0]['written'], size)
            self.assertFalse(Path(calls[0]['path']).exists())
            print('LOCAL_TLS_RECEIPT', mode, {k:v for k,v in calls[0].items() if k != 'path'}, flush=True)

    def test_exact_real_reference(self):
        self.exercise('exact')

    def test_declared_overage(self):
        self.exercise('declared-overage', subprocess.CalledProcessError)

    def test_chunked_overage(self):
        self.exercise('chunked-overage', subprocess.CalledProcessError)

    def test_short(self):
        self.exercise('short', ValueError)

    def test_mutated(self):
        self.exercise('mutated', ValueError)

    def test_no_redirect(self):
        self.exercise('redirect', ValueError)

    def test_no_retry(self):
        self.exercise('unavailable', subprocess.CalledProcessError)

    def test_deadline(self):
        self.exercise('deadline', (subprocess.CalledProcessError, subprocess.TimeoutExpired), seconds=0.3)

    def test_actual_missing_object_size_corrupt_content(self):
        self.exercise('large-bad', ValueError, oid=LARGE, size=LARGE_SIZE)

    def test_actual_missing_object_size_overage(self):
        self.exercise('large-overage', subprocess.CalledProcessError, oid=LARGE, size=LARGE_SIZE)


if __name__ == '__main__':
    unittest.main(verbosity=2)
