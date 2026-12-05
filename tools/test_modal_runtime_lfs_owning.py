"""Actual owning LFS source tests; no network, provider or launch authority."""
from pathlib import Path
from time import monotonic
from threading import Barrier,Lock
import hashlib
import shutil
import tempfile
from unittest.mock import patch
import modal_offline_repo as m
from test_modal_runtime_scale_diagnostic import COUNT,LFS_COUNT,PAYLOAD_SIZE,template,git,timed

def reject(fn,kind,fragment):
    try:fn()
    except kind as exc:
        assert fragment in str(exc),str(exc)
    else:raise AssertionError('invalid operation accepted')

def fixture():
    with tempfile.TemporaryDirectory(prefix='andarium-lfs-owning-') as td:
        tmp=Path(td).resolve()
        plain=tmp/'plain';lfs=tmp/'lfs'
        template(plain,False);template(lfs,True)
        root=tmp/'aosp';root.mkdir()
        metadata=root/'.repo/projects';metadata.mkdir(parents=True)
        projects=[]
        for n in range(COUNT):
            name='project-%04d'%n
            src=lfs if n<LFS_COUNT else plain
            tree=root/name;gd=metadata/(name+'.git')
            shutil.copytree(src/'.git',gd)
            shutil.copytree(src,tree,ignore=shutil.ignore_patterns('.git'))
            (tree/'.git').write_text('gitdir: '+str(gd)+'\n')
            projects.append(name)
        expected_oid=hashlib.sha256((lfs/'payload.bin').read_bytes()).hexdigest()
        # Replace one materialized file with its actual pinned pointer.
        # Real LFS checkout must restore it, not just recognize the pointer.
        p=root/projects[0]/'payload.bin'
        p.write_bytes(git(root/projects[0],'show','HEAD:payload.bin'))
        g=m.Guard(180,16*1024**2)
        _,elapsed=timed('OWNING_FULL_LFS',lambda:m.verify_all_project_lfs(g,root,projects,
                    payload_root=None,source_layout='sealed'))
        assert g.files==LFS_COUNT and g.bytes==LFS_COUNT*PAYLOAD_SIZE
        for name in projects[:LFS_COUNT]:
            assert hashlib.sha256((root/name/'payload.bin').read_bytes()).hexdigest()==expected_oid
        # A same-size corruption cannot pass the unchanged payload verifier.
        p.write_bytes(b'x'*PAYLOAD_SIZE)
        g=m.Guard(30,PAYLOAD_SIZE)
        reject(lambda:m.verify_lfs(g,root/projects[0],materialize=False),ValueError,'digest or stability mismatch')
        # The owning batch path rejects corrupt working content as well,
        # independently of Git LFS checkout's normal restore behavior.
        original=m._verify_discovered_lfs
        def corrupt_after_discovery(guard,project,entries,**kwargs):
            # Intercept only checkout/install in this negative test; actual
            # pointer checks, fsck and payload SHA-256 still execute.
            actual=guard.git
            def command(cwd,*args,**kw):
                if args in (('lfs','install','--local'),('lfs','checkout')):return b''
                return actual(cwd,*args,**kw)
            with patch.object(guard,'git',side_effect=command):
                return original(guard,project,entries,**kwargs)
        g=m.Guard(30,PAYLOAD_SIZE)
        with patch.object(m,'_verify_discovered_lfs',side_effect=corrupt_after_discovery):
            reject(lambda:m.verify_all_project_lfs(g,root,projects[:1],payload_root=None,source_layout='sealed'),
                   ValueError,'digest or stability mismatch')
        print('OWNING_LFS_1239_PROJECTS_POINTER_RESTORE_AND_REAL_HASH_REJECTION_PASS; NO_PROVIDER_ACCESS',flush=True)

def batch_contract():
    root=Path('/fixture')
    paths=[str(n) for n in range(8)]
    g=m.Guard(30,10)
    g.env['ANDARIUM_TEST_BINDING']='exact'
    active=0;maximum=0;reads=[];writes=[]
    lock=Lock();barrier=Barrier(4)
    sizes={'0':3,'3':4,'4':3}
    def discovery(reader,project):
        nonlocal active,maximum
        assert reader is not g and reader.deadline==g.deadline and reader.env==g.env
        assert reader.env is not g.env and reader.bytes==reader.files==0
        with lock:
            active+=1;maximum=max(active,maximum)
        try:
            barrier.wait(timeout=5)
            size=sizes.get(project.name,0)
            reader.bytes=size
            with lock:reads.append(project.name)
            return [('file','a'*64,size)] if size else []
        finally:
            with lock:active-=1
    def verify(guard,project,entries,**kwargs):
        assert guard is g and active==0 and kwargs['materialize'] is True
        assert kwargs['boundary']==root and kwargs['source_layout']=='retained-worktree'
        if project.name in '0123':assert set(reads)==set('0123') and guard.bytes==7
        else:assert set(reads)==set(paths) and guard.bytes==10
        guard.files+=len(entries)
        writes.append(project.name)
    with patch.object(m,'lfs_entries',side_effect=discovery),patch.object(m,'_verify_discovered_lfs',side_effect=verify):
        m.verify_all_project_lfs(g,root,paths,payload_root=Path('/donor'),source_layout='retained-worktree')
    assert maximum==4 and writes==paths and g.bytes==10 and g.files==3
    def pointer(reader,project):
        reader.bytes=4
        return [('file','a'*64,4)]
    # Whole-batch capacity failure precedes any materialization.
    g=m.Guard(30,15)
    with patch.object(m,'lfs_entries',side_effect=pointer),patch.object(m,'_verify_discovered_lfs') as verify:
        reject(lambda:m.verify_all_project_lfs(g,root,paths,payload_root=None,source_layout='sealed'),
               ValueError,'LFS payload reservation exceeded')
        verify.assert_not_called()
        assert g.bytes==0
    def failed(reader,project):
        if project.name=='3':raise ValueError('pointer identity mismatch')
        return pointer(reader,project)
    g=m.Guard(30,32)
    with patch.object(m,'lfs_entries',side_effect=failed),patch.object(m,'_verify_discovered_lfs') as verify:
        reject(lambda:m.verify_all_project_lfs(g,root,paths,payload_root=None,source_layout='sealed'),
               ValueError,'pointer identity mismatch')
        verify.assert_not_called()
    def bad_accounting(reader,project):
        reader.bytes=1
        return []
    with patch.object(m,'lfs_entries',side_effect=bad_accounting),patch.object(m,'_verify_discovered_lfs') as verify:
        reject(lambda:m.verify_all_project_lfs(g,root,paths,payload_root=None,source_layout='sealed'),
               ValueError,'discovery accounting differs')
        verify.assert_not_called()
    for inside in (False,True):
        g=m.Guard(30,32)
        if not inside:g.deadline=monotonic()-1
        def late(reader,project):
            g.deadline=monotonic()-1
            return pointer(reader,project)
        with patch.object(m,'lfs_entries',side_effect=late) as read,patch.object(m,'_verify_discovered_lfs') as verify:
            reject(lambda:m.verify_all_project_lfs(g,root,paths,payload_root=None,source_layout='sealed'),
                   TimeoutError,'deadline')
            verify.assert_not_called()
            assert read.call_count<=4
            if not inside:read.assert_not_called()
    print('OWNING_LFS_READ_BARRIER_SERIAL_MATERIALIZATION_ACCOUNTING_AND_DEADLINE_PASS; NO_PROVIDER_ACCESS',flush=True)

if __name__=='__main__':
    batch_contract()
    fixture()
    print('OWNING_LFS_PARALLEL_DISCOVERY_QUALIFICATION_PASS; SYNTHETIC_LOCAL_ONLY; NOT_ANDROID_PREPARATION',flush=True)
