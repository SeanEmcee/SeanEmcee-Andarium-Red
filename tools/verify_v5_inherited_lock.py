"""Disposable Git interruption test on a read-only lower and actual OverlayFS.

Uses the project repository at the pinned pre-launch commit, never a provider
image. Every Git process here operates on a new local, unshared object store.
"""
from pathlib import Path
from time import monotonic,sleep
import os
import signal
import socket
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from andarium_v5_stage import compiler_bundle
from modal_changed_layer import readonly_mount, mounted, run
from modal_v5_compile import (Guard, GRPC_PATH, verify_detached, lock_record,
                              verify_index, isolate_inherited_locks, markers)

PIN='fb258619b299a7c8457ca6a1196348f37b2ec275'


def rejected(call, reason):
    try:
        call()
    except ValueError as exc:
        if str(exc)==reason:
            return
        raise
    raise AssertionError('rejection missing')


def main(root):
    assert os.geteuid()==0 and os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted'
    assert {name for _,name in socket.if_nameindex()}=={'lo'}
    assert root.is_absolute() and root.resolve(strict=True)==root and not any(root.iterdir())
    source=Path(__file__).resolve().parents[1]
    compiler_bundle(source/'tools')
    g=Guard(105,1)
    lower,merged,backing=(root/n for n in ('source','candidate','changes'))
    upper=backing/'upper'
    work=backing/'work'
    for d in (lower,merged,backing,upper,work):
        d.mkdir(mode=0o700)
    name=GRPC_PATH
    relative=Path('.repo/projects')/(name+'.git')
    gitdir=lower/relative
    gitdir.parent.mkdir(parents=True)
    project=lower/name
    subprocess.run(['git','clone','--quiet','--no-checkout',
                    str(root.parent/'source.bundle'),str(project)],
                   env=g.env|{'GIT_ALLOW_PROTOCOL':'file'},check=True,timeout=g.remaining())
    (project/'.git').rename(gitdir)
    (project/'.git').symlink_to(os.path.relpath(gitdir,project))
    g.git(project,'checkout','-q','--detach',PIN)
    baseline=verify_index(g,lower,name,PIN)
    proc=subprocess.Popen(['git','update-index','--stdin'],cwd=project,
                          stdin=subprocess.PIPE,env=g.env)
    lock=gitdir/'index.lock'
    try:
        until=monotonic()+5
        while not lock.exists() and monotonic()<until and proc.poll() is None:
            sleep(.01)
        assert lock.is_file() and proc.poll() is None
        rejected(lambda:isolate_inherited_locks(g,lower,merged,backing,name,PIN),
                 'effective mount ID is not unique at '+str(lower))
        assert lock.exists() and proc.poll() is None
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=5)
        proc.stdin.close()
    assert proc.returncode==-signal.SIGKILL and markers(project,gitdir)==('index.lock',)
    original=lock_record(lock)
    print('REAL_INDEX_WRITE_INTERRUPTED_ACTIVE_WRITER_PROTECTED')
    def check():
        isolate_inherited_locks(g,lower,merged,backing,name,PIN)
    def exercise(case):
        run(g.deadline,'mount','--bind',str(lower),str(lower))
        try:
            run(g.deadline,'mount','-o','remount,bind,ro',str(lower))
            key=readonly_mount(lower)
            opts=(f'lowerdir={lower},upperdir={upper},workdir={work},index=on,'
                  'redirect_dir=nofollow,metacopy=off,nfs_export=off,nodev,nosuid')
            run(g.deadline,'mount','-t','overlay','overlay','-o',opts,str(merged))
            try:
                visible=merged/relative/'index.lock'
                if case=='merge':
                    rejected(check,'unresolved operation or new lock')
                    assert visible.exists() and not any(upper.iterdir())
                elif case=='dirty':
                    rejected(check,'snapshot project dirty')
                    assert visible.exists() and not any(upper.iterdir())
                elif case=='new':
                    (merged/relative/'HEAD.lock').touch(exist_ok=False)
                    rejected(check,'requires pristine overlay')
                    assert visible.exists()
                elif case=='recover':
                    rejected(lambda:verify_detached(g,merged,{name:PIN}),'unfinished Git operation')
                    check()
                    assert not visible.exists()
                    assert lock_record(merged/'.repo/v5-grpc-quarantine/index.lock')==original
                    assert verify_index(g,merged,name,PIN)==baseline
                    verify_detached(g,merged,{name:PIN})
                    g.git(merged/name,'checkout','-q',PIN,'--')
                    verify_detached(g,merged,{name:PIN})
                    assert not g.git(merged/name,'status','--porcelain')
                elif case=='remount':
                    assert not visible.exists()
                    assert lock_record(merged/'.repo/v5-grpc-quarantine/index.lock')==original
                    verify_detached(g,merged,{name:PIN})
                assert readonly_mount(lower)==key and lock_record(lock)==original
            finally:
                run(g.deadline,'umount',str(merged))
        finally:
            run(g.deadline,'umount',str(lower))
        assert not mounted(merged) and not mounted(lower)
        print('OVERLAY_PASS',case)
    merge=gitdir/'MERGE_HEAD'
    merge.write_text(PIN+'\n')
    exercise('merge')
    merge.unlink()
    extra=project/'exclusive-untracked-rejection'
    extra.touch(exist_ok=False)
    exercise('dirty')
    extra.unlink()
    # Negative tests with writes use an independent upper and work directory.
    exercise('new')
    # The production verifier requires these exact names.
    backing=root/'final'
    backing.mkdir()
    upper=backing/'upper'
    work=backing/'work'
    upper.mkdir()
    work.mkdir()
    exercise('recover')
    exercise('remount')
    assert verify_index(g,lower,name,PIN)==baseline and lock_record(lock)==original
    print('LOWER_HEAD_INDEX_LOCK_AND_WORKTREE_PRESERVED')


if __name__=='__main__':
    main(Path(sys.argv[1]))
