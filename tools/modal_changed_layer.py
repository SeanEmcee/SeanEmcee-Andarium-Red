"""Explicit bounded changed-layer persistence, independent of Modal image capture.

Use an immutable original directory image mounted at a separate lower path.
The Linux kernel captures all writes, including deletion whiteouts, Git metadata,
hardlinks and directory metadata, in a fixed-capacity ext4 upper filesystem.
Only its sealed image is published, never the 147 GB lower tree.

Requires an isolated Linux VM, exclusive root, supported loop/overlay mounts,
e2fsprogs, an externally enforced deadline, verified original lower identity,
and original prepared source/kernel/toolchain verifiers. No provider allocation,
network, automatic activation, or relaxation of existing launch admission.
"""
import argparse
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
from time import monotonic

from modal_checkpoint_transport import (PINS, ScopedMountStore, publish,
                                         verified_chunks, identity)
from modal_checkpoint_transaction import DeadlineStore
from modal_offline_repo import Guard, real_directory

GIB=1024**3
# Explicit maximum changed-layer size; not a claim that full preparation fits.
MAX_LAYER=4*GIB
MIN_LAYER=64*1024**2
MIB=1024**2


def remaining(deadline):
    t=deadline-monotonic()
    if t<=0:
        raise TimeoutError('changed-layer deadline reached')
    return t


def run(deadline,*args):
    return subprocess.run(args,check=True,stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE,timeout=remaining(deadline)).stdout


def size_ok(size):
    if type(size) is not int or not MIN_LAYER<=size<=MAX_LAYER or size%MIB:
        raise ValueError('invalid explicit changed-layer byte bound')


def empty(path):
    real_directory(path)
    if os.path.ismount(path) or any(path.iterdir()):
        raise ValueError('mount target must be an empty unmounted directory')


def nonoverlap(*paths):
    for i,p in enumerate(paths):
        for q in paths[i+1:]:
            if p.is_relative_to(q) or q.is_relative_to(p):
                raise ValueError('changed-layer paths overlap')


def check_paths(lower,image,backing,merged):
    if os.geteuid()!=0 or os.uname().sysname!='Linux':
        raise ValueError('exclusive root Linux guest required')
    for p in (lower,image.parent,backing,merged):
        real_directory(p)
        if not re.fullmatch(r'/[A-Za-z0-9_./-]+',str(p)):
            raise ValueError('unsafe mount option path')
    if not re.fullmatch(r'[A-Za-z0-9_.-]+',image.name):
        raise ValueError('unsafe layer image name')
    nonoverlap(lower,image,backing,merged)
    if not os.statvfs(lower).f_flag & os.ST_RDONLY:
        raise ValueError('original snapshot lower must be a read-only mount')
    empty(backing)
    empty(merged)


def allocate(image,size,deadline):
    size_ok(size)
    if image.exists() or image.is_symlink():
        raise FileExistsError('refusing existing changed-layer image')
    fs=os.statvfs(image.parent)
    if fs.f_bavail*fs.f_frsize<size+GIB:
        raise ValueError('insufficient fixed layer disk reserve')
    fd=os.open(image,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    try:
        os.ftruncate(fd,size)
    finally:
        os.close(fd)
    # Zero initialize inode tables now; no delayed initialization during capture.
    run(deadline,'mkfs.ext4','-q','-F','-E','lazy_itable_init=0,lazy_journal_init=0',str(image))


def image_check(image,size):
    size_ok(size)
    st=image.lstat()
    if image.resolve(strict=True)!=image or not stat.S_ISREG(st.st_mode) or st.st_size!=size or st.st_nlink!=1:
        raise ValueError('layer image size/type/identity mismatch')


def attach(lower,image,backing,merged,size,deadline,*,fresh):
    check_paths(lower,image,backing,merged)
    if fresh:
        allocate(image,size,deadline)
    image_check(image,size)
    # Refuse any repair or partial filesystem; only a clean sealed layer.
    run(deadline,'e2fsck','-fn',str(image))
    run(deadline,'mount','-t','ext4','-o','loop,nodev,nosuid',str(image),str(backing))
    try:
        if fresh:
            (backing/'upper').mkdir(mode=0o700)
            (backing/'work').mkdir(mode=0o700)
        for path in (backing/'upper',backing/'work'):
            real_directory(path)
        # Don't use lower-origin inode references or redirect/metacopy
        # features; the layer must be independently remountable over same base.
        opts='lowerdir='+str(lower)+',upperdir='+str(backing/'upper')+',workdir='+str(backing/'work')+',index=off,redirect_dir=off,metacopy=off,nodev,nosuid'
        run(deadline,'mount','-t','overlay','overlay','-o',opts,str(merged))
        if not os.path.ismount(merged):
            raise ValueError('actual overlay mount not present')
    except BaseException:
        # Never force/lazy unmount: an ambiguous mount rejects whole guest.
        run(deadline,'umount',str(backing))
        raise


def detach(backing,merged,image,size,deadline):
    # The orchestrator must terminate and verify every producer process first.
    if not os.path.ismount(merged) or not os.path.ismount(backing):
        raise ValueError('expected actual mounted layer absent')
    run(deadline,'sync','-f',str(merged))
    run(deadline,'umount',str(merged))
    run(deadline,'sync','-f',str(backing))
    run(deadline,'umount',str(backing))
    if os.path.ismount(merged) or os.path.ismount(backing):
        raise ValueError('layer not quiescent')
    image_check(image,size)
    run(deadline,'e2fsck','-fn',str(image))


def hash_image(image,size,deadline):
    image_check(image,size)
    h=hashlib.sha256()
    with image.open('rb') as f:
        before=os.fstat(f.fileno())
        n=0
        while True:
            remaining(deadline)
            b=f.read(MIB)
            if not b:
                break
            h.update(b)
            n+=len(b)
        after=os.fstat(f.fileno())
    if n!=size or (before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_size,after.st_mtime_ns,after.st_ctime_ns):
        raise ValueError('changed layer mutated while sealing')
    return h.hexdigest()


def capture(store,generation,ident,image,size,reserved,deadline):
    """Only an already detached verified layer; no live writer or full copy."""
    identity(ident)
    if not generation.startswith('layer-'):
        raise ValueError('changed-layer generation requires separate layer namespace')
    if ident.get('phase')!='source-prepared':
        raise ValueError('layer capture is source-prepared only')
    seal=hash_image(image,size,deadline)
    if ident['prepared_source_sha256']!=seal:
        raise ValueError('independent changed-layer seal mismatch')
    with image.open('rb') as f:
        result=publish(DeadlineStore(store,deadline),generation,ident,f,size,reserved)
    if hash_image(image,size,deadline)!=seal:
        raise ValueError('changed layer changed during publication')
    return result


def recover(store,generation,ident,seal,image,size,deadline):
    """Restore only the changed layer, not a source tree. Never auto-activate."""
    identity(ident)
    if not generation.startswith('layer-'):
        raise ValueError('changed-layer generation requires separate layer namespace')
    size_ok(size)
    if ident.get('phase')!='source-prepared':
        raise ValueError('wrong layer phase')
    real_directory(image.parent)
    fd=os.open(image,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    try:
        with os.fdopen(fd,'wb') as f:
            total=0
            for b in verified_chunks(DeadlineStore(store,deadline),generation,ident,seal,size):
                if len(b)>size-total or f.write(b)!=len(b):
                    raise ValueError('changed-layer restore exceeds size')
                total+=len(b)
            f.flush()
            os.fsync(f.fileno())
        if total!=size or hash_image(image,size,deadline)!=ident['prepared_source_sha256']:
            raise ValueError('restored changed-layer identity mismatch')
        run(deadline,'e2fsck','-fn',str(image))
    except BaseException:
        image.unlink()
        raise
    # Caller mounts this over exactly PINS['snapshot'] and runs all original
    # prepared-source verifiers before any use. This is not compile admission.


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=('attach-new','attach-existing','detach'))
    for key in ('lower','image','backing','merged'):
        p.add_argument('--'+key,type=Path,required=True)
    p.add_argument('--bytes',type=int,required=True)
    p.add_argument('--seconds',type=int,required=True)
    a=p.parse_args()
    if not 0<a.seconds<=1800:
        p.error('invalid deadline')
    deadline=monotonic()+a.seconds
    if a.mode=='detach':
        detach(a.backing,a.merged,a.image,a.bytes,deadline)
        print('DETACHED_CHANGED_LAYER_SHA256='+hash_image(a.image,a.bytes,deadline))
    else:
        attach(a.lower,a.image,a.backing,a.merged,a.bytes,deadline,fresh=a.mode=='attach-new')
