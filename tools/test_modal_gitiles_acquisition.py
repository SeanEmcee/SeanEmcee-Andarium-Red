import socket
import time
import unittest
from modal_gitiles_acquisition import (Acquisition, request, TARGETS, HEADER_CAP,
                                       HTTP_RESPONSE_CAP, REQUEST_CAP, PHASES)
from modal_gitiles_metadata import CAPS, TOTAL, REVISION
from modal_object_info import size_request


class AcquisitionTests(unittest.TestCase):
    def pair(self):
        a,b=socket.socketpair(); self.addCleanup(a.close); self.addCleanup(b.close)
        return a,b

    def test_fixed_targets_and_request_accounting(self):
        self.assertEqual(set(TARGETS),set(PHASES))
        ids=[f'{i:040x}' for i in range(2490)]
        payload=size_request(ids)
        self.assertEqual(len(payload),122051)
        raw=[request(p,payload if p=='sizes' else b'') for p in PHASES]
        self.assertLessEqual(sum(map(len,raw)),REQUEST_CAP)
        self.assertEqual(HTTP_RESPONSE_CAP,TOTAL+4*HEADER_CAP)
        self.assertIn(REVISION.encode(),raw[0]); self.assertIn(b'recursive=1',raw[1])
        for r in raw: self.assertIn(b'Host: android.googlesource.com\r\n',r)
        with self.assertRaises(ValueError): request('archive')
        with self.assertRaises(ValueError): request('tree',b'fetch')

    def test_plaintext_response_accounting(self):
        a,b=self.pair(); c=Acquisition(1)
        raw=b'HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nabc'
        b.sendall(raw); b.shutdown(socket.SHUT_WR)
        self.assertEqual(c.response(a,'commit'),b'abc')
        self.assertEqual(c.received,len(raw)); self.assertEqual(c.budget.counts,{'commit':3})

    def test_redirect_and_no_retry(self):
        a,b=self.pair(); c=Acquisition(1)
        b.sendall(b'HTTP/1.1 302 Found\r\nLocation: https://example.invalid/\r\nContent-Length: 1\r\n\r\nx')
        with self.assertRaises(ValueError): c.exchange(a)
        self.assertEqual(b.recv(4096),request('commit'))
        self.assertEqual(c.attempts,['commit']); self.assertTrue(c.failed)
        a2,b2=self.pair()
        with self.assertRaises(ValueError): c.exchange(a2)
        b2.setblocking(False)
        with self.assertRaises(BlockingIOError): b2.recv(1)

    def test_reject_unbounded_or_ambiguous_framing(self):
        for headers in (b'Content-Length: 65537',b'Transfer-Encoding: chunked',
                        b'Content-Length: 3\r\nContent-Length: 3',
                        b'Content-Length: 3\r\nContent-Encoding: gzip',b'X: y'):
            a,b=self.pair(); c=Acquisition(1)
            b.sendall(b'HTTP/1.1 200 OK\r\n'+headers+b'\r\n\r\n')
            with self.assertRaises(ValueError): c.exchange(a)
            self.assertTrue(c.failed); self.assertEqual(c.budget.counts,{})

    def test_absolute_deadline_stalled_peer(self):
        a,b=self.pair(); c=Acquisition(.08); t=time.monotonic()
        with self.assertRaises(TimeoutError): c.exchange(a)
        self.assertLess(time.monotonic()-t,.5)
        self.assertTrue(c.failed); self.assertEqual(c.attempts,['commit'])

    def test_bad_commit_never_advances(self):
        a,b=self.pair(); c=Acquisition(1)
        b.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\neA=='); b.shutdown(socket.SHUT_WR)
        with self.assertRaisesRegex(ValueError,'commit anchor'): c.exchange(a)
        self.assertFalse(c.bodies); self.assertEqual(c.attempts,['commit'])
        self.assertEqual(c.budget.counts,{'commit':4})

    def test_nonlocal_socket_rejected_before_request(self):
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as a:
            c=Acquisition(1)
            with self.assertRaisesRegex(ValueError,'offline fixture'): c.exchange(a)
            self.assertEqual(c.sent,0)

    def test_truncated_body_rejected(self):
        a,b=self.pair(); c=Acquisition(1)
        b.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nx'); b.shutdown(socket.SHUT_WR)
        with self.assertRaisesRegex(ValueError,'truncated HTTP body'): c.exchange(a)
        self.assertTrue(c.failed); self.assertEqual(c.budget.counts,{})

    def test_trailing_response_bytes_rejected(self):
        a,b=self.pair(); c=Acquisition(1)
        raw=b'HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nabc'
        b.sendall(raw+b'EXTRA'); b.shutdown(socket.SHUT_WR)
        with self.assertRaisesRegex(ValueError,'trailing HTTP'):
            c.response(a,'commit')
        self.assertEqual(c.received,len(raw)+1)
        self.assertEqual(c.budget.counts,{})

    def test_body_complete_but_peer_never_closes(self):
        a,b=self.pair(); c=Acquisition(.08); t=time.monotonic()
        b.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nabc')
        with self.assertRaises(TimeoutError): c.response(a,'commit')
        self.assertLess(time.monotonic()-t,.5)
        self.assertEqual(c.budget.counts,{})
