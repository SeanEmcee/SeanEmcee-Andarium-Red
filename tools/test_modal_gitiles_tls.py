"""Actual TLS on isolated local socketpairs; no upstream or provider calls."""
import base64
from pathlib import Path
import socket
import re
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import modal_gitiles_acquisition as m
from modal_gitiles_metadata import oid, ROOT


class TLSFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix='offline-gitiles-tls-')
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        # Disposable self-signed certificates, never imported into system trust.
        for label, host in [('right',m.HOST),('wrong','wrong.example.invalid'),('untrusted',m.HOST)]:
            subprocess.run(['openssl','req','-x509','-newkey','ec','-pkeyopt','ec_paramgen_curve:prime256v1',
                '-nodes','-days','1','-subj','/CN='+host,'-addext','subjectAltName=DNS:'+host,
                '-keyout',str(cls.root/(label+'.key')),'-out',str(cls.root/(label+'.crt'))],
                check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)

    def pair(self, *, cert='right', raw_response=b'', close='normal', alpn=True, chunk_size=13):
        client, server = socket.socketpair()
        server.settimeout(3)
        self.addCleanup(client.close)
        seen = {'sent':0,'received':0,'request':bytearray(),'sni':None,'error':None}
        def serve():
            try:
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                ctx.load_cert_chain(self.root/(cert+'.crt'),self.root/(cert+'.key'))
                ctx.minimum_version=ssl.TLSVersion.TLSv1_2
                if alpn: ctx.set_alpn_protocols(['http/1.1'])
                ctx.sni_callback=lambda sock,host,ctx: seen.update(sni=host)
                incoming,outgoing=ssl.MemoryBIO(),ssl.MemoryBIO()
                tls=ctx.wrap_bio(incoming,outgoing,server_side=True)
                def flush():
                    while outgoing.pending:
                        data=outgoing.read(); server.sendall(data); seen['sent']+=len(data)
                def op(fn,*args):
                    while True:
                        try: result=fn(*args)
                        except ssl.SSLWantReadError:
                            flush(); data=server.recv(65536); seen['received']+=len(data)
                            if not data: raise EOFError('client closed')
                            incoming.write(data)
                        except ssl.SSLWantWriteError: flush()
                        else: flush(); return result
                op(tls.do_handshake)
                while b'\r\n\r\n' not in seen['request']:
                    data=op(tls.read,4096)
                    if not data: raise EOFError('client closed before request')
                    seen['request'].extend(data)
                    if b'\r\n\r\n' not in seen['request'] and len(seen['request'])>4096: raise ValueError('fixture header exceeded')
                header,_,body=seen['request'].partition(b'\r\n\r\n')
                length=re.search(rb'\r\nContent-Length: ([0-9]+)',header)
                expected=len(header)+4+(int(length.group(1)) if length else 0)
                if expected>m.REQUEST_CAP: raise ValueError('fixture request exceeded')
                while len(seen['request'])<expected:
                    data=op(tls.read,min(65536,expected-len(seen['request'])))
                    if not data: raise EOFError('client closed before request body')
                    seen['request'].extend(data)
                if len(seen['request'])!=expected: raise ValueError('trailing request bytes')
                # Fragment plaintext across TLS records; buffered plaintext must
                # not depend on a new socket-readability event.
                for i in range(0,len(raw_response),chunk_size): op(tls.write,raw_response[i:i+chunk_size])
                if close=='abrupt': return
                op(tls.unwrap)
                if close=='extra': server.sendall(b'X'); seen['sent']+=1
            except (OSError,EOFError,ValueError) as exc:
                seen['error']=type(exc).__name__+': '+str(exc)
            finally:
                server.close()
        thread=threading.Thread(target=serve,daemon=True); thread.start()
        def finish():
            client.close(); thread.join(4); self.assertFalse(thread.is_alive())
        self.addCleanup(finish)
        return client,thread,seen

    def response(self, body):
        return b'HTTP/1.1 200 OK\r\nContent-Length: '+str(len(body)).encode()+b'\r\n\r\n'+body

    def call(self, c, sock, ca='right'):
        return c.exchange(sock,fixture_ca=str(self.root/(ca+'.crt')))

    def test_actual_tls_success_and_independent_record_counts(self):
        commit=b'tree '+ROOT.encode()+b'\nauthor Local <local@example.invalid> 1 +0000\ncommitter Local <local@example.invalid> 1 +0000\n\nlocal\n'
        body=base64.b64encode(commit); raw=self.response(body)
        sock,thread,seen=self.pair(raw_response=raw)
        c=m.Acquisition(3)
        # Only the local test's commit anchor changes. No production acceptance.
        with patch.object(m,'REVISION',oid('commit',commit)):
            self.assertIsNone(self.call(c,sock))
        thread.join(4); self.assertFalse(thread.is_alive()); self.assertIsNone(seen['error'])
        self.assertEqual(seen['sni'],m.HOST)
        self.assertEqual(bytes(seen['request']),m.request('commit'))
        self.assertEqual(c.bodies,{'commit':body}); self.assertEqual(c.received,len(raw))
        self.assertEqual(c.sent,len(seen['request'])); self.assertEqual(c.tls_sent,seen['received'])
        self.assertEqual(c.tls_received,seen['sent']); self.assertGreater(c.tls_received,c.received)
        self.assertLessEqual(c.tls_received+c.tls_sent,m.TLS_RECORD_CAP)
        print('TLS_RECORD_RECEIPT',c.tls_sent,c.tls_received,c.sent,c.received,flush=True)

    def test_full_aggregate_tls_body_and_record_accounting(self):
        from modal_object_info import size_request
        from modal_gitiles_metadata import CAPS, TOTAL
        c=m.Acquisition(10); sent=received=0; request_bytes=response_bytes=0
        ids=[f'{i:040x}' for i in range(2490)]
        for phase in m.PHASES:
            body=b'x'*CAPS[phase]; raw=self.response(body)
            sock,thread,seen=self.pair(raw_response=raw,chunk_size=16384)
            sock.setblocking(False)
            tls=m._TLSFixture(c,sock,str(self.root/'right.crt')); tls.handshake()
            req=m.request(phase,size_request(ids) if phase=='sizes' else b'')
            c.send(tls,req)
            self.assertEqual(c.response(tls,phase),body)
            sock.close(); thread.join(4); self.assertFalse(thread.is_alive()); self.assertIsNone(seen['error'])
            self.assertEqual(bytes(seen['request']),req)
            sent+=seen['received']; received+=seen['sent']; request_bytes+=len(req); response_bytes+=len(raw)
        self.assertEqual(sum(c.budget.counts.values()),TOTAL)
        self.assertEqual((c.tls_sent,c.tls_received),(sent,received))
        self.assertEqual((c.sent,c.received),(request_bytes,response_bytes))
        self.assertLessEqual(sent+received,m.TLS_RECORD_CAP)
        # Pure transport exercise: no historical inventory or upstream acceptance.
        self.assertEqual(c.bodies,{})
        print('TLS_AGGREGATE_RECEIPT',TOTAL,sent,received,request_bytes,response_bytes,flush=True)

    def test_wrong_hostname_rejected_before_http(self):
        sock,thread,seen=self.pair(cert='wrong'); c=m.Acquisition(3)
        with self.assertRaises(ssl.SSLCertVerificationError): self.call(c,sock,'wrong')
        self.assertEqual(c.sent,0); self.assertTrue(c.failed); self.assertEqual(c.attempts,['commit'])

    def test_untrusted_certificate_rejected_before_http(self):
        sock,thread,seen=self.pair(cert='untrusted'); c=m.Acquisition(3)
        with self.assertRaises(ssl.SSLCertVerificationError): self.call(c,sock)
        self.assertEqual(c.sent,0); self.assertTrue(c.failed)

    def test_missing_alpn_rejected(self):
        sock,thread,seen=self.pair(alpn=False); c=m.Acquisition(3)
        with self.assertRaisesRegex(ValueError,'application protocol'): self.call(c,sock)
        self.assertEqual(c.sent,0); self.assertTrue(c.failed)

    def test_abrupt_tls_eof_rejected(self):
        raw=self.response(b'eA=='); sock,thread,seen=self.pair(raw_response=raw,close='abrupt'); c=m.Acquisition(3)
        with self.assertRaises(ssl.SSLError): self.call(c,sock)
        self.assertEqual(c.budget.counts,{}); self.assertTrue(c.failed)

    def test_trailing_plaintext_rejected_and_counted(self):
        raw=self.response(b'eA=='); sock,thread,seen=self.pair(raw_response=raw+b'EXTRA'); c=m.Acquisition(3)
        with self.assertRaisesRegex(ValueError,'trailing HTTP'): self.call(c,sock)
        self.assertEqual(c.received,len(raw)+1); self.assertEqual(c.budget.counts,{}); self.assertTrue(c.failed)

    def test_trailing_ciphertext_rejected_and_counted(self):
        raw=self.response(b'eA=='); sock,thread,seen=self.pair(raw_response=raw,close='extra'); c=m.Acquisition(3)
        with self.assertRaisesRegex(ValueError,'trailing TLS'): self.call(c,sock)
        thread.join(4); self.assertFalse(thread.is_alive())
        self.assertEqual(c.tls_received,seen['sent']); self.assertEqual(c.budget.counts,{}); self.assertTrue(c.failed)

    def test_handshake_timeout_consumes_attempt(self):
        a,b=socket.socketpair(); self.addCleanup(a.close); self.addCleanup(b.close)
        c=m.Acquisition(.08); start=time.monotonic()
        with self.assertRaises(TimeoutError): self.call(c,a)
        self.assertLess(time.monotonic()-start,.5); self.assertTrue(c.failed); self.assertEqual(c.attempts,['commit'])
        self.assertGreater(c.tls_sent,0); self.assertEqual(c.sent,0)
        with self.assertRaises(ValueError): self.call(c,b)

    def test_combined_tls_record_budget_fail_closed(self):
        sock,thread,seen=self.pair(raw_response=self.response(b'eA==')); c=m.Acquisition(3)
        with patch.object(m,'TLS_RECORD_CAP',1024):
            with self.assertRaisesRegex(ValueError,'TLS record reservation'): self.call(c,sock)
            self.assertLessEqual(c.tls_sent+c.tls_received,1024)
        self.assertTrue(c.failed); self.assertEqual(c.sent,0)

    def test_tls_rejects_external_socket_before_handshake(self):
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as a:
            c=m.Acquisition(1)
            with self.assertRaisesRegex(ValueError,'offline fixture'): self.call(c,a)
            self.assertEqual(c.tls_sent+c.tls_received,0)
