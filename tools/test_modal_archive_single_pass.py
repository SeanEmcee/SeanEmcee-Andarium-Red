"""Single-pass regression and aggregate accounting tests. Local fixtures only."""
import copy
import importlib.util
import io
import random
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from time import monotonic
from test_modal_retained_archive_probe import tar, ROWS, EXPECTED, PATHS, A, oid
import modal_retained_archive_probe as probe

class Counted:
    def __init__(self,raw):self.raw=raw;self.bytes=0;self.calls=[]
    def fileno(self):return self.raw.fileno()
    def tell(self):return self.raw.tell()
    def seek(self,*args):raise AssertionError('second-pass seek forbidden')
    def read(self,n):
        self.calls.append((self.tell(),n))
        data=self.raw.read(n);self.bytes+=len(data);return data

class SinglePassTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.path=self.root/'archive.zst'
    def compress(self,data):
        import subprocess
        return subprocess.check_output(['zstd','-q','-c'],input=data,timeout=5)
    def scan(self,data,**kwargs):
        self.path.write_bytes(data)
        with self.path.open('rb',buffering=0) as f:
            c=Counted(f);r=probe.scan_zstd(c,len(data),EXPECTED,PATHS,deadline=kwargs.pop('deadline',monotonic()+5),**kwargs)
            self.assertEqual(c.bytes,r['compressed_bytes'])
            self.assertLessEqual(c.bytes,len(data));self.assertEqual(c.tell(),c.bytes)
            return r,c
    def large_archive(self):
        filler=random.Random(17).randbytes(300000)
        return self.compress(tar(ROWS+[('unrelated',filler,probe.tarfile.REGTYPE)]))
    def test_one_forward_pass_multiple_chunks(self):
        import hashlib
        data=self.large_archive();r,c=self.scan(data)
        self.assertEqual(r['status'],'complete');self.assertEqual(r['compressed_bytes'],len(data))
        self.assertEqual(r['observed_archive_sha256'],hashlib.sha256(data).hexdigest())
        self.assertGreater(len(c.calls),1);self.assertTrue(all(n<=65536 for _,n in c.calls))
        self.assertEqual([p for p,_ in c.calls],list(range(0,len(data),65536)))
    def test_partial_prefix_not_full_seal(self):
        import hashlib
        data=self.large_archive();r,c=self.scan(data,entry_cap=1)
        self.assertEqual(r['status'],'partial');self.assertEqual(r['verified'],[oid(A)])
        self.assertLess(c.bytes,len(data));self.assertIsNone(r['observed_archive_sha256'])
        self.assertEqual(r['compressed_prefix_sha256'],hashlib.sha256(data[:c.bytes]).hexdigest())
    def test_partial_all_compressed_bytes_still_not_sealed(self):
        data=self.compress(tar(ROWS));r,c=self.scan(data,entry_cap=1)
        self.assertEqual(c.bytes,len(data));self.assertIsNone(r['observed_archive_sha256'])
    def test_expired_no_reads(self):
        r,c=self.scan(self.compress(tar(ROWS)),deadline=monotonic()-1)
        self.assertEqual(c.bytes,0);self.assertEqual(r['reason'],'deadline');self.assertIsNone(r['observed_archive_sha256'])
    def test_concatenated_frames(self):
        data=tar(ROWS);r,c=self.scan(self.compress(data[:700])+self.compress(data[700:]))
        self.assertEqual(r['status'],'complete');self.assertEqual(len(r['verified']),2)
    def test_trailing_compressed_garbage(self):
        with self.assertRaises(ValueError):self.scan(self.compress(tar(ROWS))+b'not a zstd frame')
    def test_exact_input_size_and_offset(self):
        data=self.compress(tar(ROWS));self.path.write_bytes(data)
        with self.path.open('rb',buffering=0) as f:
            with self.assertRaises(ValueError):probe.scan_zstd(f,len(data)-1,EXPECTED,PATHS,deadline=monotonic()+5)
            f.read(1)
            with self.assertRaises(ValueError):probe.scan_zstd(f,len(data),EXPECTED,PATHS,deadline=monotonic()+5)
    def test_aggregate_preadmission_and_receipt(self):
        data=self.compress(tar(ROWS));self.path.write_bytes(data);opened=[]
        @contextmanager
        def fixture(root,name,size):
            opened.append(name)
            with self.path.open('rb',buffering=0) as f:yield f
        sizes={'pack-001.tar.zst':len(data),'pack-002.tar.zst':len(data),'repo-control.tar.zst':len(data)}
        layouts=dict.fromkeys(sizes,'')
        with patch.object(probe,'ARCHIVES',sizes),patch.object(probe,'confined_archive',fixture):
            r=probe.scan_existing_archives(self.root,EXPECTED,PATHS,layouts,deadline=monotonic()+5,compressed_cap=2*len(data)-1)
            self.assertEqual(opened,['pack-001.tar.zst']);self.assertEqual(set(r),set(opened))
            v=probe.validate_receipt(probe.compact_receipt(EXPECTED,r),EXPECTED,r)
            self.assertEqual(v['archive_compressed_bytes'],len(data));self.assertEqual(v['unverified_objects'],len(EXPECTED))
            opened.clear();r=probe.scan_existing_archives(self.root,EXPECTED,PATHS,layouts,deadline=monotonic()+5,compressed_cap=0)
            self.assertEqual(r,{});self.assertEqual(opened,[])
    def test_receipt_reject_partial_seal_and_aggregate_decoded(self):
        data=self.compress(tar(ROWS));r,_=self.scan(data,entry_cap=1)
        r['compressed_size']=probe.ARCHIVES['pack-001.tar.zst'];r['observed_archive_sha256']=r['compressed_prefix_sha256']
        with self.assertRaises(ValueError):probe.compact_receipt(EXPECTED,{'pack-001.tar.zst':r})
        r['observed_archive_sha256']=None;r['decoded_bytes']=probe.SCAN_CAP
        s=copy.deepcopy(r);s['compressed_size']=probe.ARCHIVES['pack-002.tar.zst']
        with self.assertRaises(ValueError):probe.compact_receipt(EXPECTED,{'pack-001.tar.zst':r,'pack-002.tar.zst':s})
    def test_snapshot_receipt_charge(self):
        with self.assertRaises(ValueError):probe.compact_receipt(EXPECTED,{'snapshot-checkout':{'status':'partial','verified':[oid(A)],'charged_logical_bytes':0}})
    def test_aggregate_cap_type(self):
        for cap in (-1,True,sum(probe.ARCHIVES.values())+1):
            with self.assertRaises(ValueError):probe.scan_existing_archives(self.root,EXPECTED,PATHS,{'pack-001.tar.zst':''},deadline=monotonic()+5,compressed_cap=cap)

if __name__=='__main__':unittest.main(verbosity=2)
