"""Read-only, nonpromotable upstream distribution and local coverage research.
No blob downloads, provider access, transport admission or new authority.
"""
import hashlib
import json
from pathlib import Path
from time import monotonic
from modal_offline_repo import Guard, object_report
from modal_upstream_recovery_inventory import inventory, sizes, MAX_OBJECT
from modal_retained_donor_target import REVISION, OID, EXACT_TREE_PROOF, EXPECTED_BLOBS
from modal_upstream_selective_pack import HISTORICAL_LOGICAL, INVENTORY_SHA256, SIZE_REPORT_SHA256, historical_headroom
from modal_compact_topology import CompactCapacity, EGRESS_CEILING

def exact_report(ids,raw):
    if hashlib.sha256(('\n'.join(ids)+'\n').encode()).hexdigest()!=INVENTORY_SHA256:
        raise ValueError('historical inventory seal differs')
    if hashlib.sha256(raw).hexdigest()!=SIZE_REPORT_SHA256:
        raise ValueError('historical raw size receipt differs')
    found=sizes(raw,ids)
    if len(found)!=EXPECTED_BLOBS or sum(found.values())!=HISTORICAL_LOGICAL or max(found.values())!=64495908 or found[OID]!=19:
        raise ValueError('historical aggregate or target differs')
    return found

def distribution(found,cap):
    if not found or any(type(n) is not int or not 0<=n<=MAX_OBJECT for n in found.values()):
        raise ValueError('invalid size distribution')
    h=historical_headroom(cap);limit=h['per_pass_envelope_bytes']
    order=sorted(found.items(),key=lambda x:(x[1],x[0]))
    bins=[]
    lower=0
    for upper in (1024,64*1024,1024**2,limit,16*1024**2,64*1024**2):
        group=[n for _,n in order if lower<=n<=upper]
        bins.append({'min_bytes':lower,'max_bytes':upper,'objects':len(group),'logical_bytes':sum(group)})
        lower=upper+1
    total=sum(found.values())
    def smallest_prefix(budget):
        used=count=0
        for _,n in order:
            if used+n>budget:break
            used+=n;count+=1
        return {'objects':count,'logical_bytes':used}
    def minimum_largest_count(required):
        if required<=0:return 0
        used=count=0
        for _,n in reversed(order):
            used+=n;count+=1
            if used>=required:return count
        raise ValueError('coverage requirement impossible')
    # This is an optimistic uncompressed envelope screen, not admission:
    # framing and any representation overhead would reduce the headroom.
    raw_required=max(0,total-limit)
    logical_required=max(0,total-EGRESS_CEILING)
    return {'objects':len(order),'logical_bytes':total,'bins':bins,
            'top_10_logical_bytes':sum(n for _,n in order[-10:]),
            'top_50_logical_bytes':sum(n for _,n in order[-50:]),
            'larger_than_pass_objects':sum(n>limit for _,n in order),
            'larger_than_pass_logical_bytes':sum(n for _,n in order if n>limit),
            'optimistic_raw_pass_prefix':smallest_prefix(limit),
            'minimum_local_logical_bytes':logical_required,
            'minimum_local_objects_for_logical_limit':minimum_largest_count(logical_required),
            'minimum_local_bytes_for_uncompressed_pass':raw_required,
            'minimum_local_objects_for_uncompressed_pass':minimum_largest_count(raw_required),
            'pass_envelope_bytes':limit,'live_admitted':False}

def local_coverage(local,revision,target,expected,*,deadline,read_cap,expected_count=None):
    """Verify existing subset only; no missing-object fetch or materialization.

    Execute inside network isolation with external hard timeout. Only this
    local Git store is measured, not the retained provider Volume.
    Metadata alone is never credited. Reject size drift or hash mismatch.
    """
    if type(read_cap) is not int or not 0<=read_cap<=EGRESS_CEILING:
        raise ValueError('invalid local verification budget')
    proof,ids=inventory(local,revision,target,deadline=deadline,expected_count=expected_count)
    if set(ids)!=set(expected):raise ValueError('expected object membership differs')
    g=Guard(max(1,min(120,int(deadline-monotonic()))),1)
    g.deadline=min(g.deadline,deadline);g.env['GIT_NO_REPLACE_OBJECTS']='1'
    found,missing=object_report(g,local,('git','--no-replace-objects'),ids,allow_missing=True,boundary=local)
    if set(found)&set(missing) or set(found)|set(missing)!=set(ids):
        raise ValueError('local coverage partition differs')
    if any(n!=expected[oid] or n>MAX_OBJECT for oid,n in found.items()):
        raise ValueError('local object size differs from exact report')
    if sum(found.values())>read_cap:raise ValueError('local verification budget exceeded')
    for oid,n in sorted(found.items()):
        raw=g.git(local,'--no-replace-objects','cat-file','blob',oid,cap=n)
        if len(raw)!=n or hashlib.sha1(b'blob '+str(n).encode()+b'\0'+raw).hexdigest()!=oid:
            raise ValueError('local blob identity differs')
    g.remaining()
    return {'verified_objects':len(found),'verified_logical_bytes':sum(found.values()),
            'missing_objects':len(missing),'missing_logical_bytes':sum(expected[x] for x in missing),
            'verified_ids_sha256':hashlib.sha256((''.join(x+'\n' for x in sorted(found))).encode()).hexdigest(),
            'scope':'local-examined-store-only','provider_verified':False,'live_admitted':False}

if __name__=='__main__':
    import sys
    if len(sys.argv)!=4:raise SystemExit('require exact report ids, raw report, local tree store')
    ids=json.loads(Path(sys.argv[1]).read_text());raw=Path(sys.argv[2]).read_bytes()
    found=exact_report(ids,raw)
    local=Path(sys.argv[3]).resolve(strict=True)
    proof,actual=inventory(local,REVISION,OID,deadline=monotonic()+20,expected_count=EXPECTED_BLOBS)
    if proof!=EXACT_TREE_PROOF or actual!=ids:raise ValueError('exact independent tree inventory differs')
    record=json.loads((Path(__file__).resolve().parent.parent/'docs/modal-compact-sixth-corrected-authorization.json').read_text())
    cap=CompactCapacity(**record['capacity'])
    print('EXACT_PRODUCTION_SIZE_DISTRIBUTION='+json.dumps(distribution(found,cap),sort_keys=True),flush=True)
    print('EXAMINED_TREE_ONLY_STORE_COVERAGE='+json.dumps(local_coverage(local,REVISION,OID,found,deadline=monotonic()+30,read_cap=0,expected_count=EXPECTED_BLOBS),sort_keys=True),flush=True)
    print('EXACT_SIZE_RECEIPT_AND_LOCAL_COVERAGE_SCREEN_PASS; NO_PROVIDER_ACCESS',flush=True)
