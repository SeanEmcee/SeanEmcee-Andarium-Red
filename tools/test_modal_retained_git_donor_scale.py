"""Scale and mount confinement of the retained donor repair; no provider."""
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from time import monotonic
import modal_offline_repo as m
from test_modal_retained_git_donor import git,oid,reject,PROJECT,BASE
from modal_promotion_guard import push_filters,DIR,BRANCH

COUNT=2490
BRANCH_REVIEW='review/modal-retained-git-donor-scale-20261205'
WORKFLOW='andarium-retained-git-donor-scale-review.yml'

def payload(i):
    # Distinct actual blobs, varying sizes, no synthetic inventory-only rows.
    return ('fixture-%04d\n'%i).encode()+hashlib.sha256(str(i).encode()).digest()*(16+i%128)

def setup(root):
    donor=root/'donor'/PROJECT
    candidate=root/'candidate'
    gd=candidate/'.repo/projects'/(PROJECT+'.git')
    donor.mkdir(parents=True);gd.parent.mkdir(parents=True)
    git(donor,'init','--object-format=sha1','-q')
    for i in range(COUNT):
        name=donor/('group-%02d'%(i%16))/('file-%04d'%i)
        name.parent.mkdir(exist_ok=True)
        name.write_bytes(payload(i))
    git(donor,'add','.')
    git(donor,'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','scale fixture')
    rev=git(donor,'rev-parse','HEAD').decode()
    git(donor,'config','uploadpack.allowFilter','true')
    git(root,'-c','protocol.file.allow=always','clone','--bare','--filter=blob:none','--no-local',donor.as_uri(),str(gd))
    for i in range(COUNT):
        o=oid(payload(i))
        (donor/'.git/objects'/o[:2]/o[2:]).unlink()
    (root/'rev').write_text(rev)
    (root/'other').mkdir()
    (root/'other'/'file-0000').write_bytes(payload(0))

def check(root):
    donor=root/'donor'/PROJECT
    candidate=root/'candidate'
    gd=candidate/'.repo/projects'/(PROJECT+'.git')
    rev=(root/'rev').read_text()
    args=('git','--git-dir='+str(gd))
    g=m.Guard(110,1)
    expected={oid(payload(i)):len(payload(i)) for i in range(COUNT)}
    assert len(expected)==COUNT
    found,missing=m.required_blobs(g,candidate,PROJECT,rev)
    assert not found and set(missing)==set(expected)
    # Exact bytes on a separately mounted read-only directory are still
    # outside the admitted donor mount. Refuse even matching hashes.
    if os.environ.get('ANDARIUM_NESTED_MOUNT')=='1':
        reject(lambda:m.pinned_donor_file(g,donor,('group-00','file-0000'),oid(payload(0)),donor_root=root/'donor'),fragment='crosses admitted read-only mount')
        assert m.required_blobs(g,candidate,PROJECT,rev)==(found,missing)
        print('EXACT_HASH_NESTED_READONLY_MOUNT_REJECTED; NO_PROVIDER_ACCESS',flush=True)
        return
    total=sum(expected.values())
    start=monotonic()
    assert m.deliver_missing_blobs(g,candidate,root/'donor',PROJECT,rev,total)==total
    elapsed=monotonic()-start
    assert elapsed<85,elapsed
    assert m.required_blobs(g,candidate,PROJECT,rev)==(expected,[])
    assert m.object_report(g,donor,('git',),sorted(expected),allow_missing=True,boundary=root/'donor')==({},sorted(expected))
    assert m.deliver_missing_blobs(g,candidate,root/'donor',PROJECT,rev,0)==0
    print('ACTUAL_FULL_2490_BLOB_DELIVERY_PASS objects=%d bytes=%d seconds=%.3f'%(COUNT,total,elapsed),flush=True)
    for parts in (('..','other','file-0000'),('/etc/passwd',),('group-00','..','file-0000')):
        reject(lambda:m.pinned_donor_file(g,donor,parts,oid(payload(0)),donor_root=root/'donor'),fragment='invalid pinned donor component')
    g.deadline=monotonic()-1
    reject(lambda:m.pinned_donor_file(g,donor,('group-00','file-0000'),oid(payload(0)),donor_root=root/'donor'),TimeoutError)
    print('DONOR_COMPONENT_AND_ABSOLUTE_DEADLINE_GATES_PASS; NO_PROVIDER_ACCESS',flush=True)

def audit():
    root=Path(__file__).resolve().parent.parent
    source=git(root,'rev-parse','HEAD').decode()
    assert git(root,'rev-parse','HEAD^').decode()==BASE
    paths=git(root,'ls-tree','-r','--name-only',source,'--',DIR).decode().splitlines()
    changes=git(root,'diff','--name-only','--no-renames',BASE,source).decode().splitlines()
    assert len(paths)==101 and len(changes)==6
    assert not any(re.fullmatch(r'docs/modal-.*\.json',p) for p in changes)
    def matches(branch):
        result=[]
        for path in paths:
            f=push_filters(git(root,'show',source+':'+path).decode())
            if f and branch in f['branches'] and any(re.fullmatch(re.escape(p).replace(r'\*','[^/]*'),c) for p in f['paths'] for c in changes):
                result.append(path.removeprefix(DIR))
        return sorted(result)
    isolated=matches(BRANCH_REVIEW);production=matches(BRANCH)
    assert isolated==[WORKFLOW],isolated
    assert 'andarium-compact-preparation-once.yml' not in production
    assert 'andarium-large-git-inventory-review.yml' in production
    print('EXACT_ISOLATED_TRIGGER_INVENTORY='+json.dumps(isolated),flush=True)
    print('EXACT_PRODUCTION_TRIGGER_INVENTORY='+json.dumps(production),flush=True)
    # Deliberately do not qualify historical execution routes as compatible.
    # All six attempts consumed; promotion and any new owner authority are
    # outside this review. Keep original production bodies byte-identical.
    for name in production:
        path=DIR+name
        assert git(root,'show',source+':'+path)==git(root,'show',BASE+':'+path)
    print('HISTORICAL_PRODUCTION_TRIGGERS_UNCHANGED; PROMOTION_BLOCKED',flush=True)

if __name__=='__main__':
    if sys.argv[1:] == ['--audit']:audit()
    else:
        mode,raw=sys.argv[1:]
        {'--create':setup,'--check':check}[mode](Path(raw).resolve(strict=True))
