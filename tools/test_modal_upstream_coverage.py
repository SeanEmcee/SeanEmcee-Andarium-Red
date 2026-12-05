"""Targeted partial coverage and distribution tests; no provider access."""
import json
import subprocess
import tempfile
from pathlib import Path
from time import monotonic
from modal_upstream_coverage import *
from test_modal_retained_git_donor import reject,oid

def git(root,*args):
    return subprocess.check_output(['git','-C',str(root),*args],timeout=10).strip().decode()
def run():
    record=json.loads((Path(__file__).resolve().parent.parent/'docs/modal-compact-sixth-corrected-authorization.json').read_text())
    cap=CompactCapacity(**record['capacity'])
    h=historical_headroom(cap)
    sample={'a'*40:0,'b'*40:19,'c'*40:h['per_pass_envelope_bytes'],'d'*40:h['per_pass_envelope_bytes']+1}
    p=distribution(sample,cap)
    assert sum(x['objects'] for x in p['bins'])==4
    assert sum(x['logical_bytes'] for x in p['bins'])==sum(sample.values())
    assert p['larger_than_pass_objects']==1 and p['optimistic_raw_pass_prefix']=={'objects':2,'logical_bytes':19}
    assert p['minimum_local_objects_for_uncompressed_pass']==2
    reject(lambda:distribution({'a'*40:MAX_OBJECT+1},cap))
    with tempfile.TemporaryDirectory() as td:
        root=Path(td).resolve();git(root,'init','--object-format=sha1','-q')
        a=b'first\n';b=b'second\n'
        (root/'a').write_bytes(a);(root/'b').write_bytes(b)
        git(root,'add','.');git(root,'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','fixture')
        rev=git(root,'rev-parse','HEAD');expected={oid(a):len(a),oid(b):len(b)}
        (root/'.git/objects'/oid(b)[:2]/oid(b)[2:]).unlink()
        def check(e=expected,cap=len(a),deadline=None):
            return local_coverage(root,rev,oid(a),e,deadline=monotonic()+20 if deadline is None else deadline,read_cap=cap,expected_count=2)
        p=check()
        assert p['verified_objects']==1 and p['verified_logical_bytes']==len(a)
        assert p['missing_objects']==1 and p['missing_logical_bytes']==len(b)
        assert not p['provider_verified'] and not p['live_admitted']
        reject(lambda:check(cap=len(a)-1))
        reject(lambda:check(expected|{oid(a):len(a)+1}))
        reject(lambda:check({oid(a):len(a)}))
        reject(lambda:check(deadline=monotonic()-1),TimeoutError)
    print('PARTIAL_LOCAL_COVERAGE_AND_DISTRIBUTION_GATES_PASS; NO_PROVIDER_ACCESS',flush=True)
if __name__=='__main__':run()
