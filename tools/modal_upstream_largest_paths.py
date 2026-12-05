"""Exact pinned top-object path map and local-only checkout evidence.
Research, never a provider inspection or a recovery authorization.
"""
import hashlib
import json
from pathlib import Path
from time import monotonic
from contextlib import closing
from modal_offline_repo import Guard, real_directory, pinned_donor_file
from modal_retained_donor_target import REVISION, OID, PROJECT, EXPECTED_BLOBS, EXACT_TREE_PROOF
from modal_upstream_coverage import exact_report
from modal_upstream_recovery_inventory import inventory, OID_RE, MAX_OBJECT

def largest_paths(local,revision,target,expected,*,deadline,count=50):
    if type(count) is not int or not 0<count<=50 or count>len(expected):
        raise ValueError('invalid selected count')
    proof,ids=inventory(local,revision,target,deadline=deadline,expected_count=len(expected))
    if set(ids)!=set(expected) or any(type(n) is not int or not 0<=n<=MAX_OBJECT for n in expected.values()):
        raise ValueError('exact size membership differs')
    order=sorted(ids,key=lambda x:(expected[x],x),reverse=True)[:count]
    paths={oid:[] for oid in order}
    g=Guard(max(1,min(20,int(deadline-monotonic()))),1)
    g.deadline=min(g.deadline,deadline);g.env['GIT_NO_REPLACE_OBJECTS']='1'
    aliases=0
    with closing(g.tree_records(local,'git','--no-replace-objects','ls-tree','-r','-z','--full-tree',revision)) as rows:
        for row in rows:
            meta,sep,name=row.partition(b'\t')
            fields=meta.split(b' ')
            if not sep or len(fields)!=3:raise ValueError('invalid pinned path entry')
            oid=fields[2].decode('ascii')
            if oid not in paths:continue
            if fields[1]!=b'blob' or fields[0] not in (b'100644',b'100755',b'120000'):
                raise ValueError('selected object type differs')
            path=name.decode('utf-8',errors='strict')
            if not path or len(path)>512 or any(p in ('','.','..') for p in path.split('/')):
                raise ValueError('selected path outside scope')
            aliases+=1
            if aliases>7583:raise ValueError('selected alias bound')
            paths[oid].append({'path':path,'mode':fields[0].decode()})
    result=[]
    for oid in order:
        aliases=sorted(paths[oid],key=lambda p:p['path'])
        if not aliases or len({x['path'] for x in aliases})!=len(aliases):
            raise ValueError('missing or duplicate selected aliases')
        result.append({'oid':oid,'bytes':expected[oid],'paths':aliases,
                       'regular_aliases':sum(x['mode']!='120000' for x in aliases)})
    return proof,result

def local_checkout_evidence(donor_root,local,revision,target,expected,*,deadline,read_cap,count=50):
    """Existing local read-only checkout only, no creation, fallback or fetch.
    Verify at most one regular alias per selected blob; missing first alias
    is not proof all other representations are absent. No live provider claim.
    """
    from modal_changed_layer import readonly_mount
    real_directory(donor_root)
    before=readonly_mount(donor_root)
    if before[2] not in (b'ext4',b'xfs',b'btrfs',b'tmpfs'):
        raise ValueError('unsupported local donor filesystem')
    if type(read_cap) is not int or not 0<=read_cap<=1024**3:
        raise ValueError('invalid local read reservation')
    _,rows=largest_paths(local,revision,target,expected,deadline=deadline,count=count)
    g=Guard(max(1,min(120,int(deadline-monotonic()))),1);g.deadline=min(g.deadline,deadline)
    used=0;verified=[];unverified=[]
    for row in rows:
        regular=[x['path'] for x in row['paths'] if x['mode']!='120000']
        if not regular or row['bytes']>read_cap-used:
            unverified.append(row['oid']);continue
        # Charge before attempting a read, never refund on missing path.
        used+=row['bytes']
        try:
            raw=pinned_donor_file(g,donor_root/PROJECT,tuple(regular[0].split('/')),
                                  row['oid'],donor_root=donor_root,expected_size=row['bytes'])
        except FileNotFoundError:
            unverified.append(row['oid']);continue
        verified.append({'oid':row['oid'],'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest()})
    if readonly_mount(donor_root)!=before:raise ValueError('local donor mount drift')
    g.remaining()
    return {'verified':verified,'unverified':unverified,'charged_bytes':used,
            'scope':'existing-local-checkout-only','provider_verified':False,'live_admitted':False}

if __name__=='__main__':
    import sys
    if len(sys.argv)!=4:raise SystemExit('exact ids, size receipt, tree store required')
    ids=json.loads(Path(sys.argv[1]).read_text());found=exact_report(ids,Path(sys.argv[2]).read_bytes())
    proof,rows=largest_paths(Path(sys.argv[3]).resolve(strict=True),REVISION,OID,found,deadline=monotonic()+20)
    if proof!=EXACT_TREE_PROOF or len(rows)!=50 or sum(x['bytes'] for x in rows)!=834103418:
        raise ValueError('historical largest-object receipt differs')
    raw=(json.dumps(rows,sort_keys=True,separators=(',',':'))+'\n').encode()
    if len(raw)>1024**2:raise ValueError('largest path receipt bound')
    for index,row in enumerate(rows,1):
        print('LARGEST_PINNED_OBJECT='+json.dumps({'rank':index}|row,sort_keys=True),flush=True)
    print('LARGEST_PATH_RECEIPT='+json.dumps({'objects':len(rows),'logical_bytes':sum(x['bytes'] for x in rows),'aliases':sum(len(x['paths']) for x in rows),'sha256':hashlib.sha256(raw).hexdigest(),'receipt_bytes':len(raw),'provider_verified':False},sort_keys=True),flush=True)
    print('EXACT_LARGEST_PATH_MEMBERSHIP_PASS; NO_PROVIDER_ACCESS',flush=True)
