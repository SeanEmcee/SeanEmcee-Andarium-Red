"""Targeted real-project-count and failure tests of the owning source."""
from pathlib import Path
from time import monotonic
from threading import Lock,Barrier
import shutil
import tempfile
from unittest.mock import patch,Mock
import modal_offline_repo as m
from test_modal_runtime_scale_diagnostic import COUNT,LFS_COUNT,template,git,timed

def reject(fn,kind,fragment=None):
    try:fn()
    except kind as exc:
        if fragment:assert fragment in str(exc),str(exc)
    else:raise AssertionError('unsafe project operation accepted')

def real_project_count():
    with tempfile.TemporaryDirectory(prefix='andarium-owned-project-count-') as td:
        tmp=Path(td).resolve();plain=tmp/'plain';lfs=tmp/'lfs'
        revisions={False:template(plain,False),True:template(lfs,True)}
        root=tmp/'aosp';root.mkdir()
        metadata=root/'.repo/projects';metadata.mkdir(parents=True)
        expected={}
        for n in range(COUNT):
            name='project-%04d'%n;is_lfs=n<LFS_COUNT
            src=lfs if is_lfs else plain
            tree=root/name;gd=metadata/(name+'.git')
            shutil.copytree(src/'.git',gd)
            shutil.copytree(src,tree,ignore=shutil.ignore_patterns('.git'))
            (tree/'.git').write_text('gitdir: '+str(gd)+'\n')
            expected[name]=revisions[is_lfs]
        g=m.Guard(180,1)
        def inventory():
            return m.verify_pinned_inventory(g,root,expected,payload_root=None,source_layout='sealed',max_git_bytes=0)
        actual,t=timed('OWNING_INVENTORY',inventory)
        assert actual==0 and g.bytes==g.files==0
        def clean():return m.verify_clean_worktrees(g,root,expected)
        timed('OWNING_CLEANLINESS',clean)
        tail=list(expected)[-1]
        name=root/tail/'file-000'
        original=name.read_bytes();name.write_bytes(b'modified fixture')
        reject(clean,ValueError,'dirty source project: '+tail)
        name.write_bytes(original)
        untracked=root/tail/'untracked';untracked.write_text('dirty')
        reject(clean,ValueError,'dirty source project: '+tail)
        untracked.unlink()
        # Delete an actual loose pinned blob in only the disposable fixture.
        oid=git(root/tail,'rev-parse','HEAD:file-000').decode().strip()
        blob=metadata/(tail+'.git')/'objects'/oid[:2]/oid[2:]
        raw=blob.read_bytes();blob.unlink()
        reject(lambda:m.verify_pinned_inventory(g,root,{tail:expected[tail]},
            payload_root=None,source_layout='sealed',max_git_bytes=0),ValueError,'pinned checkout objects absent: '+tail)
        blob.write_bytes(raw)
        assert m.verify_pinned_inventory(g,root,{tail:expected[tail]},payload_root=None,
                   source_layout='sealed',max_git_bytes=0)==0
        m.verify_clean_worktrees(g,root,{tail:expected[tail]})
        print('OWNING_1239_PROJECT_INVENTORY_CLEANLINESS_AND_ACTUAL_MISSING_OBJECT_PASS; NO_PROVIDER_ACCESS',flush=True)

def batch_contract():
    # Controlled fixtures test scheduling and accounting, not actual donor
    # filesystem correctness (unchanged delivery already independently tested).
    root=Path('/fixture');donor=Path('/read-only-fixture')
    items={str(n):'a'*40 for n in range(8)}
    state={'active':0,'max':0,'reads':[],'writes':[]}
    lock=Lock();barrier=Barrier(4)
    def reader(g,aosp,path,revision):
        with lock:
            state['active']+=1
            state['max']=max(state['max'],state['active'])
        try:
            barrier.wait(timeout=5)
            with lock:state['reads'].append(path)
            return {},['b'*40] if path in ('0','3','4') else []
        finally:
            with lock:state['active']-=1
    def delivery(g,aosp,donor,path,revision,budget):
        assert state['active']==0
        if path in ('0','3'):assert set(state['reads'])==set('0123')
        if path=='4':assert set(state['reads'])==set(items)
        state['writes'].append((path,budget))
        return {'0':4,'3':3,'4':3}[path]
    g=m.Guard(30,1)
    with patch.object(m,'required_blobs',side_effect=reader),patch.object(m,'deliver_missing_blobs',side_effect=delivery):
        assert m.verify_pinned_inventory(g,root,items,payload_root=donor,source_layout='retained-worktree',max_git_bytes=10)==10
    assert state['max']==4 and state['writes']==[('0',10),('3',6),('4',3)]
    assert g.bytes==g.files==0
    def missing(*args):return {},['b'*40]
    for bad in (-1,11,True):
        with patch.object(m,'required_blobs',side_effect=missing),patch.object(m,'deliver_missing_blobs',return_value=bad) as deliver:
            reject(lambda:m.verify_pinned_inventory(g,root,items,payload_root=donor,source_layout='retained-worktree',max_git_bytes=10),ValueError,'aggregate reservation')
            deliver.assert_called_once()
    def failed(g,aosp,path,revision):
        if path=='3':raise ValueError('failed read before delivery')
        return missing()
    with patch.object(m,'required_blobs',side_effect=failed),patch.object(m,'deliver_missing_blobs') as deliver:
        reject(lambda:m.verify_pinned_inventory(g,root,items,payload_root=donor,source_layout='retained-worktree',max_git_bytes=10),ValueError,'failed read')
        deliver.assert_not_called()
    # Expired before scheduling, and expiration in a batch, must both
    # prevent later work and delivery. No deadline renewal by the executor.
    for expire_inside in (False,True):
        g=m.Guard(30,1)
        def late(*args):
            g.deadline=monotonic()-1
            return missing()
        if not expire_inside:g.deadline=monotonic()-1
        with patch.object(m,'required_blobs',side_effect=late) as read,patch.object(m,'deliver_missing_blobs') as deliver:
            reject(lambda:m.verify_pinned_inventory(g,root,items,payload_root=donor,source_layout='retained-worktree',max_git_bytes=10),TimeoutError)
            assert 0<=read.call_count<=4
            if not expire_inside:read.assert_not_called()
            deliver.assert_not_called()
        g.git=Mock(return_value=b'')
        reject(lambda:m.verify_clean_worktrees(g,root,items),TimeoutError)
        g.git.assert_not_called()
    print('OWNING_BOUNDED_READ_BARRIER_SERIAL_DELIVERY_AGGREGATE_CAP_AND_DEADLINE_PASS; NO_PROVIDER_ACCESS',flush=True)

if __name__=='__main__':
    batch_contract()
    real_project_count()
    print('OWNING_OFFLINE_GIT_PARALLEL_READ_QUALIFICATION_PASS; SYNTHETIC_LOCAL_ONLY; NOT_ANDROID_PREPARATION',flush=True)
