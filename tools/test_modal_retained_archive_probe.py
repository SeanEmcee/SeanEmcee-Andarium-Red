import hashlib,io,json,subprocess,tarfile,tempfile,unittest
from pathlib import Path
from time import monotonic
from modal_retained_archive_probe import *

def oid(raw):return hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()
A=b'19-byte-test-value!'; B=b'other contents'; L=b'a'
EXPECTED={oid(A):len(A),oid(B):len(B),oid(L):len(L)}
PATHS={'p/a':(oid(A),'100644'),'p/alias':(oid(A),'100644'),'p/b':(oid(B),'100755'),'p/link':(oid(L),'120000')}
def tar(rows):
    out=io.BytesIO()
    with tarfile.open(fileobj=out,mode='w',format=tarfile.USTAR_FORMAT) as t:
        for name,data,kind in rows:
            h=tarfile.TarInfo(name);h.type=kind
            if kind==tarfile.REGTYPE:h.size=len(data);t.addfile(h,io.BytesIO(data))
            else:h.linkname=data.decode();t.addfile(h)
    return out.getvalue()
ROWS=[('p/a',A,tarfile.REGTYPE),('p/alias',A,tarfile.REGTYPE),('p/link',L,tarfile.SYMTYPE)]
class Tests(unittest.TestCase):
    def scan(self,raw,**kw):return scan_tar(io.BytesIO(raw),EXPECTED,PATHS,deadline=kw.pop('deadline',monotonic()+5),**kw)
    def test_exact_alias_symlink(self):
        r=self.scan(tar(ROWS));self.assertEqual(r['status'],'complete');self.assertEqual(r['verified'],sorted([oid(A),oid(L)]))
    def test_partial_decoded(self):
        r=self.scan(tar(ROWS),decoded_cap=1536);self.assertEqual(r['status'],'partial');self.assertEqual(r['reason'],'decoded-cap');self.assertEqual(r['verified'],[oid(A)])
    def test_partial_entries(self):
        r=self.scan(tar(ROWS),entry_cap=1);self.assertEqual(r['status'],'partial');self.assertEqual(r['verified'],[oid(A)])
    def test_deadline(self):
        r=self.scan(tar(ROWS),deadline=monotonic()-1);self.assertEqual(r['verified'],[]);self.assertEqual(r['reason'],'deadline')
    def test_wrong_blob(self):
        with self.assertRaises(ValueError):self.scan(tar([('p/a',b'X'*len(A),tarfile.REGTYPE)]))
    def test_duplicate_path(self):
        with self.assertRaises(ValueError):self.scan(tar(ROWS[:1]*2))
    def test_hardlink(self):
        with self.assertRaises(ValueError):self.scan(tar([('p/a',b'p/b',tarfile.LNKTYPE)]))
    def test_escape(self):
        for path in ['../p/a','/p/a','p/../a']:
            with self.subTest(path=path),self.assertRaises(ValueError):self.scan(tar([(path,A,tarfile.REGTYPE)]))
    def test_wrong_symlink(self):
        with self.assertRaises(ValueError):self.scan(tar([('p/link',b'b',tarfile.SYMTYPE)]))
    def test_truncated(self):
        with self.assertRaises(ValueError):self.scan(tar(ROWS)[:700])
    def test_trailing_data(self):
        with self.assertRaises(ValueError):self.scan(tar(ROWS)+b'bad')
    def test_extension(self):
        with self.assertRaises(ValueError):self.scan(tar([('longlink',b'a',tarfile.GNUTYPE_LONGNAME)]))
    def test_incomplete_map(self):
        with self.assertRaises(ValueError):scan_tar(io.BytesIO(tar(ROWS)),EXPECTED,{'p/a':PATHS['p/a']},deadline=monotonic()+5)
    def test_zstd(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'p.zst';p.write_bytes(subprocess.check_output(['zstd','-q','-c'],input=tar(ROWS),timeout=5))
            with p.open('rb') as f:r=scan_zstd(f,p.stat().st_size,EXPECTED,PATHS,deadline=monotonic()+5)
            self.assertEqual(r['verified'],sorted([oid(A),oid(L)]));self.assertEqual(r['observed_archive_sha256'],hashlib.sha256(p.read_bytes()).hexdigest());self.assertFalse(r['producer_seal_verified'])
            p.write_bytes(p.read_bytes()[:-4])
            with p.open('rb') as f,self.assertRaises(ValueError):scan_zstd(f,p.stat().st_size,EXPECTED,PATHS,deadline=monotonic()+5)
    def test_receipt(self):
        r=self.scan(tar(ROWS));r.update(compressed_bytes=ARCHIVES['pack-001.tar.zst'],compressed_size=ARCHIVES['pack-001.tar.zst'],compressed_prefix_sha256='a'*64,observed_archive_sha256='a'*64,producer_seal_verified=False)
        sources={'pack-001.tar.zst':r,'snapshot-checkout':{'status':'partial','verified':[oid(A)],'charged_logical_bytes':len(A)}}
        raw=compact_receipt(EXPECTED,sources);v=validate_receipt(raw,EXPECTED,sources)
        self.assertEqual(v['verified_objects'],2);self.assertEqual(v['unverified_objects'],1);self.assertEqual(v['verified_logical_bytes'],len(A)+len(L));self.assertFalse(v['provider_verified'])
        with self.assertRaises(ValueError):validate_receipt(raw.replace(b'"verified_objects":2',b'"verified_objects":3'),EXPECTED,sources)
    def test_wrong_archive_seal(self):
        r=self.scan(tar(ROWS));r.update(compressed_bytes=ARCHIVES['pack-001.tar.zst'],compressed_size=ARCHIVES['pack-001.tar.zst'],compressed_prefix_sha256='a'*64,observed_archive_sha256='invalid',producer_seal_verified=False)
        with self.assertRaises(ValueError):compact_receipt(EXPECTED,{'pack-001.tar.zst':r})
if __name__=='__main__':unittest.main(verbosity=2)
