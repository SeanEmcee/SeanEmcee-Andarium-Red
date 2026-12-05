"""Executable real Git offline verification and protocol parser tests."""
import subprocess
import tempfile
from pathlib import Path
from time import monotonic
from modal_upstream_recovery_inventory import *
from test_modal_retained_git_donor import reject,oid

def git(root,*args):
    return subprocess.check_output(['git','-C',str(root),*args],timeout=10).strip().decode()
def pkt(s):return ('%04x'%(len(s)+4)).encode()+s
def report(*rows):return b''.join(pkt(x+b'\n') for x in rows)+b'0000'
def run():
    a='a'*40;b='b'*40;ids=[a,b]
    assert capabilities(report(b'version 2',b'object-format=sha1',b'object-info'))[b'object-info']==b''
    assert b'object-info' not in capabilities(report(b'version 2',b'fetch=shallow'))
    reject(lambda:capabilities(report(b'version 2',b'object-format=sha256')))
    reject(lambda:capabilities(report(b'version 2',b'object-info',b'object-info')))
    assert size_request(ids).endswith(b'0000')
    assert sizes(report(b'size',(a+' 19').encode(),(b+' 0').encode()),ids)=={a:19,b:0}
    for bad in (report(b'size',(a+' 19').encode()),report(b'size',(a+' 19').encode(),(a+' 19').encode()),report(b'size',(a+' ').encode(),(b+' 0').encode()),report(b'size',(a+' -1').encode(),(b+' 0').encode()),b'000fabc',report(b'size',(a+' 19').encode(),(b+' 0').encode())+b'extra'):
        reject(lambda bad=bad:sizes(bad,ids))
    with tempfile.TemporaryDirectory() as td:
        root=Path(td).resolve();git(root,'init','--object-format=sha1','-q')
        one=b'fixture-one\n';two=b'fixture-two\n'
        (root/'a').write_bytes(one);(root/'b').write_bytes(two);(root/'duplicate').write_bytes(one)
        git(root,'add','.');git(root,'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','fixture')
        rev=git(root,'rev-parse','HEAD');total=len(one)+len(two)
        p=verified_existing(root,rev,oid(one),deadline=monotonic()+20,remaining_bytes=total,expected_count=2)
        assert p['payload_bytes']==total and p['unique_blobs']==2 and not p['provider_verified']
        reject(lambda:verified_existing(root,rev,oid(one),deadline=monotonic()+20,remaining_bytes=total-1,expected_count=2))
        (root/'.git/objects'/oid(two)[:2]/oid(two)[2:]).unlink()
        reject(lambda:verified_existing(root,rev,oid(one),deadline=monotonic()+20,remaining_bytes=total,expected_count=2))
        reject(lambda:verified_existing(root,rev,oid(one),deadline=monotonic()-1,remaining_bytes=total,expected_count=2),TimeoutError)
    print('UPSTREAM_METADATA_PARSER_AND_OFFLINE_EXACT_MEMBERSHIP_PASS; NO_PROVIDER_ACCESS',flush=True)
if __name__=='__main__':run()
