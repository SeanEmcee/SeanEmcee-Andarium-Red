"""Targeted selective-pack tests; no upstream payload or provider access."""
import json
import hashlib
import subprocess
import tempfile
from pathlib import Path
from time import monotonic
from modal_upstream_selective_pack import *
from test_modal_retained_git_donor import reject,oid

def git(root,*args):
    return subprocess.check_output(['git','-C',str(root),*args],timeout=10).strip().decode()

def test():
    root=Path(__file__).resolve().parent.parent
    # Original immutable capacity evidence, not refreshed owner consent.
    record=json.loads((root/'docs/modal-compact-sixth-corrected-authorization.json').read_text())
    cap=CompactCapacity(**record['capacity'])
    h=historical_headroom(cap)
    assert h['minimum_local_logical_bytes']==7185241
    assert h['egress_bytes']==22554868 and h['per_pass_envelope_bytes']==5638717
    assert h['storage_bytes']==1796774296
    assert not h['live_admitted']
    print('HISTORICAL_ADDITIVE_RECOVERY_HEADROOM='+json.dumps(h,sort_keys=True),flush=True)
    with tempfile.TemporaryDirectory() as td:
        local=Path(td).resolve()
        git(local,'init','--object-format=sha1','-q')
        raw=[b'A'*1024**2,b'B'*1024**2,bytes(range(256))*4096]
        for n,b in enumerate(raw):(local/str(n)).write_bytes(b)
        (local/'duplicate').write_bytes(raw[0])
        git(local,'add','.')
        git(local,'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','fixture')
        rev=git(local,'rev-parse','HEAD');ids=sorted(oid(x) for x in raw)
        def pack(selected,logical=3*1024**2,encoded=128*1024,deadline=None):
            return selective_pack(local,rev,oid(raw[0]),selected,deadline=monotonic()+20 if deadline is None else deadline,
                                  logical_cap=logical,pack_cap=encoded,expected_count=3)
        result=pack(ids[:2])
        assert result['selected_objects']==2 and result['pinned_objects']==3 and not result['complete_inventory']
        assert result['logical_bytes']==2*1024**2 and result['pack_bytes']<128*1024
        assert not result['provider_verified'] and not result['live_admitted']
        # Independently check the example envelope; not a measured wire budget.
        assert capacity_check(cap,logical_bytes=result['logical_bytes'],pack_bytes=result['pack_bytes'],pass_envelope_bytes=128*1024)['reserved_additional_transfer_bytes']==512*1024
        reject(lambda:capacity_check(cap,logical_bytes=HISTORICAL_LOGICAL,pack_bytes=32,pass_envelope_bytes=32))
        reject(lambda:capacity_check(cap,logical_bytes=19,pack_bytes=32,pass_envelope_bytes=h['per_pass_envelope_bytes']+1))
        reject(lambda:pack(ids[:2],logical=2*1024**2-1))
        reject(lambda:pack(sorted(ids+['0'*40])))
        reject(lambda:pack(ids[:2],deadline=monotonic()-1),TimeoutError)
        reject(lambda:pack(ids[:2],encoded=32),subprocess.CalledProcessError)
        # Verify incompleteness fails before pack creation.
        missing=ids[-1]
        (local/'.git/objects'/missing[:2]/missing[2:]).unlink()
        reject(lambda:pack(ids))
        reject(live_transport_gate)
        print('SELECTIVE_COMPRESSED_FIXTURE='+json.dumps(result,sort_keys=True),flush=True)
    print('SELECTIVE_PACK_EXACT_MEMBERSHIP_READBACK_AND_ADDITIVE_LIMITS_PASS; NO_PROVIDER_ACCESS',flush=True)
if __name__=='__main__':test()
