"""Reproduce missing promised blob with exact legacy Git; local fixture only."""
from pathlib import Path
import hashlib
import os
import subprocess
import sys

import modal_offline_repo as m

PROJECT='prebuilts/build-tools'
PRESENT=b'present fixture object\n'
MISSING=b'missing promised fixture object\n'

def git(cwd,*args,data=None):
    return subprocess.check_output(['git',*args],cwd=cwd,input=data,timeout=30).strip()

def oid(data):
    return hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()

def paths(root):
    return root/'donor'/PROJECT,root/'candidate',root/'candidate'/'.repo/projects'/(PROJECT+'.git')

def create(root):
    donor,candidate,gitdir=paths(root)
    donor.mkdir(parents=True)
    gitdir.parent.mkdir(parents=True)
    git(donor,'init','--object-format=sha1','-q')
    (donor/'present').write_bytes(PRESENT)
    (donor/'missing').write_bytes(MISSING)
    git(donor,'add','present','missing')
    git(donor,'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','fixture')
    git(donor,'config','uploadpack.allowFilter','true')
    git(root,'-c','protocol.file.allow=always','clone','--bare','--filter=blob:none','--no-local',donor.as_uri(),str(gitdir))
    # Keep genuine promisor configuration and pack markers. Materialize
    # exactly one blob; the other is absent from the candidate store.
    assert git(candidate,'--git-dir='+str(gitdir),'hash-object','-w','--stdin',data=PRESENT).decode()==oid(PRESENT)
    assert list((gitdir/'objects/pack').glob('*.promisor'))

def check(root):
    donor,candidate,gitdir=paths(root)
    assert git(root,'--version')==b'git version 2.39.5'
    assert os.statvfs(root/'donor').f_flag & os.ST_RDONLY
    revision=git(donor,'rev-parse','HEAD').decode()
    args=('git','--git-dir='+str(gitdir))
    guard=m.Guard(60,1)
    original=(gitdir/'config').read_bytes()
    donor_config=(donor/'.git/config').read_bytes()
    assert b'promisor = true' in original
    # Reproduce exact legacy command with the production no-network/no-lazy
    # environment. A successful report would invalidate this reproducer.
    old=subprocess.run([*args,'cat-file','--batch-check=%(objectname) %(objecttype) %(objectsize)'],
        cwd=candidate,env=guard.env,input=(oid(MISSING)+'\n').encode(),
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=10)
    assert old.returncode==128 and b'promisor remote' in old.stderr,(old.returncode,old.stdout,old.stderr)
    print('ACTUAL_LEGACY_PROMISOR_BATCH_FAILURE_REPRODUCED git=2.39.5 exit=128',flush=True)
    found,missing=m.required_blobs(guard,candidate,PROJECT,revision)
    assert found=={oid(PRESENT):len(PRESENT)} and missing==[oid(MISSING)]
    # Exact read-only retained donor delivery, aggregate budget and OID
    # verification preserved. Nothing is fetched and donor is immutable.
    try:m.deliver_missing_blobs(guard,candidate,root/'donor',PROJECT,revision,len(MISSING)-1)
    except ValueError as e:assert 'aggregate reservation exceeded' in str(e),str(e)
    else:raise AssertionError('insufficient donor byte reservation accepted')
    assert m.required_blobs(guard,candidate,PROJECT,revision)==(found,missing)
    assert m.deliver_missing_blobs(guard,candidate,root/'donor',PROJECT,revision,len(MISSING))==len(MISSING)
    assert m.required_blobs(guard,candidate,PROJECT,revision)==({oid(PRESENT):len(PRESENT),oid(MISSING):len(MISSING)},[])
    assert (gitdir/'config').read_bytes()==original and (donor/'.git/config').read_bytes()==donor_config
    assert git(candidate,'--git-dir='+str(gitdir),'cat-file','blob',oid(MISSING))==MISSING.strip()
    # Missing donor and wrong object type must fail closed.
    for o in ('f'*40,revision):
        try:m.object_report(guard,donor,('git',),[o],allow_missing=False,boundary=root/'donor')
        except ValueError:pass
        else:raise AssertionError('invalid donor object accepted')
    print('ACTUAL_LEGACY_PROMISOR_LOCAL_DONOR_DELIVERY_PASS; NO_PROVIDER_ACCESS',flush=True)

if __name__=='__main__':
    mode,raw=sys.argv[1:]
    root=Path(raw).resolve(strict=True)
    {'--create':create,'--check':check}[mode](root)
