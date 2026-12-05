"""Receipt regressions with synthetic pins only in the test harness.

The positive fixture uses real reconstruction and object-info parsing, never
claims acceptance of the historical upstream objects or production pins.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import modal_gitiles_acquisition as a
import modal_gitiles_receipt as r
import modal_gitiles_supervisor as s
from modal_gitiles_metadata import oid, reconstruct, verify_sizes
from modal_object_info import size_request


def fixture():
    ids=sorted(hashlib.sha1(str(i).encode()).hexdigest() for i in range(2490))
    rows=[dict(mode=0o100644,type='blob',id=x,name=f'f{i:04d}') for i,x in enumerate(ids)]
    tree=b''.join(b'100644 '+v['name'].encode()+b'\0'+bytes.fromhex(v['id']) for v in rows)
    root=oid('tree',tree)
    commit=b'tree '+root.encode()+b'\nauthor Fixture <test@example.invalid> 1 +0000\ncommitter Fixture <test@example.invalid> 1 +0000\n\nfixture\n'
    rev=oid('commit',commit)
    def pkt(v): return f'{len(v)+4:04x}'.encode()+v
    bodies={'commit':base64.b64encode(commit),'tree':b")]}'\n"+json.dumps({'id':root,'entries':rows}).encode(),
            'capabilities':pkt(b'version 2\n')+pkt(b'object-info\n')+b'0000',
            'sizes':pkt(b'size\n')+b''.join(pkt(x.encode()+b' 7\n') for x in ids)+b'0000'}
    return rev,root,bodies


def inventory(tree,commit):
    rev,root,_=fixture()
    return reconstruct(tree,commit,revision=rev,root=root)


def fixture_verify(bodies):
    _,_,expected=fixture()
    result=inventory(bodies['tree'],bodies['commit'])
    found,req=verify_sizes(result['ids'],bodies['capabilities'],bodies['sizes'],r.digest(expected['sizes']))
    return {'ids':result['ids'],'sizes':found,'request_bytes':len(req),'live_admitted':False}


def fixture_worker(args):
    rev,root,_=fixture()
    # Test-only anchors and verifier; actual committed controller and worker.
    with patch.multiple(a,REVISION=rev,ROOT=root,verify_inventory=inventory,verify=fixture_verify):
        if len(args)==7: # exact baseline worker had no staging descriptor
            s.worker(int(args[0]),float(args[1]),args[2],list(map(int,args[3:])))
        else:
            s.worker(int(args[0]),float(args[1]),args[2],int(args[3]),list(map(int,args[4:])))


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.journal=Path(tmp.name)/'attempt'
        self.rev,self.root,self.bodies=fixture(); self.raw=r.encode(self.bodies)
        self.end=time.monotonic()+10
        self.report={'state':'verified','error_type':None,'live_admitted':False,'public_transport_qualified':False,
            'counters':{'attempts':list(a.PHASES),'accepted_bodies':{p:len(v) for p,v in self.bodies.items()},
            'http_sent':sum(len(a.request(p,b'x'*122051 if p=='sizes' else b'')) for p in a.PHASES),
            'http_received':sum(map(len,self.bodies.values()))+400,'tls_sent':0,'tls_received':0}}

    def intent(self):
        self.journal.mkdir()
        s.record(self.journal/'intent.json',{'revision':r.REVISION,'root':r.ROOT,'inventory_sha256':r.INVENTORY_SHA,
            'report_sha256':r.REPORT_SHA,'end':self.end,'body_reservation':r.TOTAL,'scope':'offline-fixture'})

    def test_exact_maximum_bundle_and_malformed_lengths(self):
        bodies={p:b'x'*r.CAPS[p] for p in a.PHASES}
        raw=r.encode(bodies)
        self.assertEqual(len(raw),r.BODY_CAP); self.assertEqual(r.decode(raw),bodies)
        for bad in (raw[:-1],raw+b'x',b'',raw[:8]+b'\0'*4+raw[12:]):
            with self.assertRaises(ValueError): r.decode(bad)

    def test_original_production_pins_reject_fixture(self):
        self.intent()
        with self.assertRaisesRegex(ValueError,'commit anchor differs'): r.publish(self.journal,self.raw,self.report,self.end)
        self.assertFalse((self.journal/'bodies.bin').exists()); self.assertFalse((self.journal/'result.json').exists())

    def test_actual_worker_parent_delivery_and_readback(self):
        clients=[]; peers=[]; threads=[]; seen={}; errors=[]
        for phase in a.PHASES:
            client,peer=socket.socketpair(); clients.append(client); peers.append(peer)
            self.addCleanup(client.close); self.addCleanup(peer.close)
            peer.settimeout(5)
            def serve(p=phase,sock=peer):
                try:
                    payload=size_request(inventory(self.bodies['tree'],self.bodies['commit'])['ids']) if p=='sizes' else b''
                    expected=a.request(p,payload); data=bytearray()
                    while len(data)<len(expected):
                        chunk=sock.recv(len(expected)-len(data))
                        if not chunk: raise EOFError('fixture request incomplete')
                        data.extend(chunk)
                    seen[p]=bytes(data)
                    body=self.bodies[p]
                    sock.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: '+str(len(body)).encode()+b'\r\n\r\n'+body)
                    sock.shutdown(socket.SHUT_WR)
                except Exception as exc: errors.append(str(exc))
                finally: sock.close()
            t=threading.Thread(target=serve); t.start(); threads.append(t)
        actual=subprocess.Popen
        def launch(cmd,**kw):
            return actual([sys.executable,'-B','-E','-s','-c','import sys; from test_modal_gitiles_receipt import fixture_worker; fixture_worker(sys.argv[1:])',*cmd[6:]],cwd=Path(__file__).parent,**kw)
        with patch.object(r,'verify',side_effect=fixture_verify) as verify, patch.object(s.subprocess,'Popen',side_effect=launch):
            report=s.run_once(self.journal,clients,8)
            self.assertEqual(report['state'],'verified',report)
            bodies,proof=r.recover(self.journal)
            self.assertEqual(bodies,self.bodies); self.assertEqual(len(proof['ids']),2490)
            self.assertEqual(verify.call_count,3)
        for t in threads: t.join(6); self.assertFalse(t.is_alive())
        self.assertEqual(errors,[]); self.assertEqual(set(seen),set(a.PHASES))
        self.assertEqual((self.journal/'bodies.bin').read_bytes(),self.raw)
        self.assertEqual(report['body_sha256'],r.digest(self.raw))
        # The real pinned verifier must still reject this synthetic receipt.
        with self.assertRaisesRegex(ValueError,'commit anchor differs'): r.recover(self.journal)
        print('SYNTHETIC_RECEIPT_DELIVERY',len(self.raw),report['body_sha256'],flush=True)

    def test_readback_seals_and_no_overwrite(self):
        self.intent()
        with patch.object(r,'verify',side_effect=fixture_verify):
            r.publish(self.journal,self.raw,self.report,self.end)
            self.assertEqual(r.recover(self.journal)[0],self.bodies)
            with self.assertRaises(ValueError): r.publish(self.journal,self.raw,self.report,self.end)
            with self.assertRaises(FileExistsError): r.atomic(self.journal/'bodies.bin',b'x')
            p=self.journal/'bodies.bin'; p.chmod(0o600); p.write_bytes(self.raw[:-1]+b'x')
            with self.assertRaisesRegex(ValueError,'receipt seal differs'): r.recover(self.journal)

    def test_counter_mismatch_and_expired_publication(self):
        self.intent()
        bad=self.report|{'counters':self.report['counters']|{'http_sent':0}}
        with patch.object(r,'verify',side_effect=fixture_verify):
            with self.assertRaisesRegex(ValueError,'accounting outside'): r.publish(self.journal,self.raw,bad,self.end)
            with self.assertRaises(TimeoutError): r.atomic(self.journal/'bodies.bin',self.raw,time.monotonic()-1)
        self.assertFalse((self.journal/'bodies.bin').exists())

    def test_actual_crash_before_marker_rejected(self):
        self.intent(); self.crash_after('bodies.bin')
        self.assertTrue((self.journal/'bodies.bin').exists()); self.assertFalse((self.journal/'result.json').exists())
        with self.assertRaises(FileNotFoundError): r.recover(self.journal)
        self.assert_consumed()

    def test_actual_crash_after_marker_read_only_recovery(self):
        self.intent(); self.crash_after('result.json')
        before={p.name:p.read_bytes() for p in self.journal.iterdir()}
        with patch.object(r,'verify',side_effect=fixture_verify): self.assertEqual(r.recover(self.journal)[0],self.bodies)
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.journal.iterdir()})
        self.assert_consumed()

    def crash_after(self,name):
        child=os.fork()
        if child==0:
            actual=r.atomic
            def interrupted(path,raw,end=None):
                actual(path,raw,end)
                if path.name==name: os._exit(72)
            try:
                with patch.object(r,'verify',side_effect=fixture_verify),patch.object(r,'atomic',side_effect=interrupted):
                    r.publish(self.journal,self.raw,self.report,self.end)
            except BaseException: os._exit(73)
            os._exit(74)
        _,status=os.waitpid(child,0); self.assertEqual(os.waitstatus_to_exitcode(status),72)

    def assert_consumed(self):
        pairs=[socket.socketpair() for _ in range(4)]
        try:
            with self.assertRaises(FileExistsError): s.run_once(self.journal,[p[0] for p in pairs],2)
        finally:
            for pair in pairs:
                for sock in pair: sock.close()
