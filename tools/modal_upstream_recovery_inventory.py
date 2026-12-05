"""Public upstream size discovery and offline recovery-object verification.

Research only. No Modal client, provider operations, new execution authority,
or production delivery integration. The exact pinned tree, not a remote
size claim, defines membership. Never treat a size report as content proof.
"""
import hashlib
import json
from contextlib import closing
from pathlib import Path
import re
from time import monotonic
from modal_offline_repo import Guard, object_report, real_directory
from modal_retained_donor_target import prove_tree, EXACT_TREE_PROOF, REVISION, OID, EXPECTED_BLOBS

from modal_object_info import META_CAP, OID_RE, packets, capabilities, size_request, sizes

MAX_OBJECT=64*1024**2

def inventory(local,revision,oid,*,deadline,expected_count=None):
    proof=prove_tree(local,revision,oid,deadline=deadline,expected_blobs=expected_count)
    g=Guard(max(1,min(20,int(deadline-monotonic()))),1)
    g.deadline=min(g.deadline,deadline)
    g.env['GIT_NO_REPLACE_OBJECTS']='1'
    ids=set()
    with closing(g.tree_records(local,'git','--no-replace-objects','ls-tree','-r','-z','--full-tree',revision)) as rows:
        for row in rows:
            meta,sep,name=row.partition(b'\t')
            fields=meta.split(b' ')
            if not sep or not name or len(fields)!=3 or not OID_RE.fullmatch(fields[2].decode('ascii')):
                raise ValueError('invalid pinned inventory')
            if fields[1]==b'blob':ids.add(fields[2].decode())
            elif fields[1]!=b'commit':raise ValueError('unexpected pinned object kind')
    if len(ids)!=proof['unique_blobs']:raise ValueError('tree inventory count mismatch')
    return proof,sorted(ids)

def verified_existing(local,revision,oid,*,deadline,remaining_bytes,expected_count=None):
    # Only existing local objects; no fetch, writes, provider mount or
    # allocation. The outer executor must enforce network isolation.
    if type(remaining_bytes) is not int or not 0<=remaining_bytes<=1024**3:
        raise ValueError('invalid existing recovery reservation')
    real_directory(local)
    proof,ids=inventory(local,revision,oid,deadline=deadline,expected_count=expected_count)
    g=Guard(max(1,min(120,int(deadline-monotonic()))),1)
    g.deadline=min(g.deadline,deadline);g.env['GIT_NO_REPLACE_OBJECTS']='1'
    found,missing=object_report(g,local,('git','--no-replace-objects'),ids,allow_missing=True,boundary=local)
    if missing or set(found)!=set(ids):raise ValueError('existing recovery objects incomplete')
    total=sum(found.values())
    if total>remaining_bytes or any(n>MAX_OBJECT for n in found.values()):
        raise ValueError('existing recovery byte reservation exceeded')
    # Read each exact blob only after complete inventory admission.
    for identity in ids:
        size=found[identity]
        raw=g.git(local,'--no-replace-objects','cat-file','blob',identity,cap=size)
        if len(raw)!=size or hashlib.sha1(b'blob '+str(size).encode()+b'\0'+raw).hexdigest()!=identity:
            raise ValueError('existing recovery blob identity mismatch')
    return proof|{'payload_bytes':total,'max_blob_bytes':max(found.values()),'scope':'local-existing-git-objects-only','provider_verified':False}

if __name__=='__main__':
    import sys
    if len(sys.argv)==3 and sys.argv[1]=='--capabilities':
        caps=capabilities(Path(sys.argv[2]).read_bytes())
        print('PUBLIC_UPSTREAM_CAPABILITIES='+json.dumps(sorted(x.decode() for x in caps)),flush=True)
        print('PUBLIC_OBJECT_INFO_ADVERTISED='+str(b'object-info' in caps).upper(),flush=True)
    elif len(sys.argv)==5 and sys.argv[1]=='--request':
        caps=capabilities(Path(sys.argv[2]).read_bytes())
        if b'object-info' not in caps or b'filter' not in caps.get(b'fetch',b'').split():
            raise ValueError('metadata-only protocol unavailable')
        proof,ids=inventory(Path(sys.argv[3]).resolve(strict=True),REVISION,OID,deadline=monotonic()+20,expected_count=EXPECTED_BLOBS)
        if proof!=EXACT_TREE_PROOF:raise ValueError('exact pinned inventory receipt differs')
        dest=Path(sys.argv[4])
        dest.mkdir(exist_ok=False)
        (dest/'ids.json').write_text(json.dumps(ids))
        (dest/'request').write_bytes(size_request(ids))
    elif len(sys.argv)==4 and sys.argv[1]=='--sizes':
        ids=json.loads(Path(sys.argv[2]).read_text())
        found=sizes(Path(sys.argv[3]).read_bytes(),ids)
        if len(found)!=EXPECTED_BLOBS or found.get(OID)!=19:raise ValueError('known exact object size or inventory count differs')
        print('PUBLIC_UPSTREAM_SIZE_REPORT='+json.dumps({'objects':len(found),'logical_bytes':sum(found.values()),'max_blob_bytes':max(found.values()),'target_bytes':found[OID],'inventory_sha256':hashlib.sha256(('\n'.join(ids)+'\n').encode()).hexdigest(),'size_report_sha256':hashlib.sha256(Path(sys.argv[3]).read_bytes()).hexdigest(),'content_verified':False},sort_keys=True),flush=True)
    else:raise SystemExit('explicit metadata-only capability audit required')
