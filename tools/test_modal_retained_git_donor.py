"""Real local Git retained-donor missing-object reproducer; no provider."""
from pathlib import Path
import hashlib
import importlib.util
import os
import subprocess
import sys
import tempfile
import modal_offline_repo as m

PROJECT='prebuilts/build-tools'
BASE='a5e2ca6f8fa4b7d160af94109bf4554d63ca359c'
def git(cwd,*args,data=None):
    return subprocess.check_output(['git',*args],cwd=cwd,input=data,timeout=30).strip()
def oid(data):
    return hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()
def reject(fn,kind=ValueError,fragment=None):
    try:fn()
    except kind as e:
        if fragment:assert fragment in str(e),str(e)
    else:raise AssertionError('invalid donor accepted')
def setup(root):
    donor=root/'donor'/PROJECT
    candidate=root/'candidate'
    gd=candidate/'.repo/projects'/(PROJECT+'.git')
    donor.mkdir(parents=True);gd.parent.mkdir(parents=True)
    git(donor,'init','--object-format=sha1','-q')
    (donor/'nested').mkdir()
    for i in range(3):
        (donor/'nested'/str(i)).write_bytes(('retained-'+str(i)+'\n').encode())
    git(donor,'add','.')
    git(donor,'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','fixture')
    rev=git(donor,'rev-parse','HEAD').decode()
    # Actual Git bare clone with no blobs, then remove loose donor blobs
    # while preserving its materialized checkout, commit and tree.
    git(donor,'config','uploadpack.allowFilter','true')
    git(root,'-c','protocol.file.allow=always','clone','--bare','--filter=blob:none','--no-local',donor.as_uri(),str(gd))
    blobs={oid((donor/'nested'/str(i)).read_bytes()):i for i in range(3)}
    for o in blobs:
        (donor/'.git/objects'/o[:2]/o[2:]).unlink()
    # Real 2490-object report, matching the failed cardinality without
    # falsely asserting these are the actual production object bytes.
    big=[oid(('absent-fixture-'+str(i)).encode()) for i in range(2489)]
    big.append('0018ad1e20f62a4bb426908c9397ee1253954cd5')
    (root/'inventory').write_text('\n'.join(sorted(big))+'\n')
    (root/'rev').write_text(rev)
    # Separate fixture with corrupt worktree representation.
    bad=root/'bad'/PROJECT
    import shutil
    shutil.copytree(donor,bad)
    (bad/'nested/2').write_bytes(b'wrong content')
    escape=root/'escape'/PROJECT
    shutil.copytree(donor,escape)
    (escape/'nested/2').unlink()
    (escape/'nested/2').symlink_to('/etc/passwd')
def check(root):
    donor=root/'donor'/PROJECT;candidate=root/'candidate'
    gd=candidate/'.repo/projects'/(PROJECT+'.git')
    rev=(root/'rev').read_text()
    args=('git','--git-dir='+str(gd))
    g=m.Guard(95,1)
    assert os.statvfs(root/'donor').f_flag & os.ST_RDONLY
    assert os.statvfs(root/'bad').f_flag & os.ST_RDONLY
    assert os.statvfs(root/'escape').f_flag & os.ST_RDONLY
    # Execute exact original owning source, not a rewritten imitation.
    raw=git(Path(m.__file__).resolve().parent.parent,'show',BASE+':tools/modal_offline_repo.py')
    with tempfile.TemporaryDirectory() as td:
        p=Path(td)/'old.py';p.write_bytes(raw+b'\n')
        spec=importlib.util.spec_from_file_location('old_repo',p)
        old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
        oldg=old.Guard(50,1)
        before=old.required_blobs(oldg,candidate,PROJECT,rev)
        assert len(before[1])==3 and not before[0]
        inventory=(root/'inventory').read_text().splitlines()
        assert len(inventory)==2490
        assert old.object_report(oldg,donor,('git',),inventory,allow_missing=True,boundary=root/'donor')==({},inventory)
        reject(lambda:old.object_report(oldg,donor,('git',),['0018ad1e20f62a4bb426908c9397ee1253954cd5'],allow_missing=False,boundary=root/'donor'),fragment='unexpected local or retained blob report')
        reject(lambda:old.deliver_missing_blobs(oldg,candidate,root/'donor',PROJECT,rev,1000),fragment='unexpected local or retained blob report')
    print('ACTUAL_GIT_MISSING_DONOR_REPORT_REPRODUCED fixture_objects=2490; PRODUCTION_DONOR_UNINSPECTED',flush=True)
    found,missing=m.required_blobs(g,candidate,PROJECT,rev)
    assert not found and len(missing)==3
    assert m.object_report(g,donor,('git',),inventory,allow_missing=True,boundary=root/'donor')==({},inventory)
    reject(lambda:m.object_report(g,donor,('git',),[rev],allow_missing=True,boundary=root/'donor'),fragment='non-blob')
    for name,err in [('bad',ValueError),('escape',OSError)]:
        reject(lambda:m.deliver_missing_blobs(g,candidate,root/name,PROJECT,rev,1000),err)
        assert m.required_blobs(g,candidate,PROJECT,rev)==(found,missing)
    reject(lambda:m.deliver_missing_blobs(g,candidate,root/'donor',PROJECT,rev,1),fragment='aggregate reservation exceeded')
    assert m.required_blobs(g,candidate,PROJECT,rev)==(found,missing)
    sizes={oid((donor/'nested'/str(i)).read_bytes()):len((donor/'nested'/str(i)).read_bytes()) for i in range(3)}
    assert m.deliver_missing_blobs(g,candidate,root/'donor',PROJECT,rev,sum(sizes.values()))==sum(sizes.values())
    assert m.required_blobs(g,candidate,PROJECT,rev)==(sizes,[])
    assert m.deliver_missing_blobs(g,candidate,root/'donor',PROJECT,rev,0)==0
    assert m.object_report(g,donor,('git',),list(sizes),allow_missing=True,boundary=root/'donor')==({},list(sizes))
    print('PINNED_DONOR_CHECKOUT_EXACT_SHA_AND_READBACK_PASS; NO_PROVIDER_ACCESS',flush=True)
    print('DONOR_WRONG_TYPE_HASH_SYMLINK_AND_BYTE_BUDGET_REJECTION_PASS; NO_PROVIDER_ACCESS',flush=True)
if __name__=='__main__':
    mode,raw=sys.argv[1:]
    {'--create':setup,'--check':check}[mode](Path(raw).resolve(strict=True))
