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
MAX_LAYER=8*GIB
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


def mount_rows(path):
    """Exact mountpoint rows, retaining the kernel's namespace mount ID."""
    target=os.fsencode(path)
    matches=[]
    with open('/proc/self/mountinfo','rb') as f:
        for line in f:
            left,sep,right=line.rstrip(b'\n').partition(b' - ')
            if not sep:
                raise ValueError('invalid mountinfo')
            fields=left.split(b' ')
            fs=right.split(b' ')
            if len(fields)<6 or len(fs)<3 or not fields[0].isdigit():
                raise ValueError('invalid mountinfo record')
            decoded=re.sub(rb'\\([0-7]{3})',lambda m:bytes([int(m[1],8)]),fields[4])
            if decoded==target:
                matches.append((int(fields[0]),fields[5],fs[0],fs[1],fs[2]))
    if len({r[0] for r in matches})!=len(matches):
        raise ValueError('duplicate kernel mount ID at '+str(path))
    return tuple(matches)


def mount_record(path):
    """Keep strict unstacked semantics for mutable mounts and cleanup."""
    matches=mount_rows(path)
    if len(matches)>1:
        raise ValueError('stacked mounts at '+str(path))
    return matches[0][1:] if matches else None


def descriptor_mount_id(fd):
    """Kernel mount ID of the opened object, not mount-table ordering."""
    with open('/proc/self/fdinfo/'+str(fd),'rb') as f:
        ids=[line.split(b':',1)[1].strip() for line in f if line.startswith(b'mnt_id:')]
    if len(ids)!=1 or not ids[0].isdigit() or int(ids[0])<=0:
        raise ValueError('missing or ambiguous descriptor mount ID')
    return int(ids[0])


def select_mount(rows,mount_id,path):
    matches=[row for row in rows if row[0]==mount_id]
    if len(matches)!=1:
        raise ValueError('effective mount ID is not unique at '+str(path))
    return matches[0]


def readonly_mount(path):
    """Admit only a stable, effective read-only mount at an exact input root.

    Provider input mounts may be stacked. The kernel-resolved O_PATH
    descriptor identifies the visible mount even when hidden mounts share
    its path. Never select a row by ordering, filesystem type or guess.
    Mutable mounts retain mount_record's strict unstacked requirement.
    """
    real_directory(path)
    flags=os.O_PATH|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC
    fd=os.open(path,flags)
    try:
        before=mount_rows(path)
        mid=descriptor_mount_id(fd)
        row=select_mount(before,mid,path)
        options=row[1].split(b',')
        if options.count(b'ro')!=1 or b'rw' in options or not os.fstatvfs(fd).f_flag & os.ST_RDONLY:
            raise ValueError('effective input mount is writable: '+str(path))
        again=os.open(path,flags)
        try:
            first=os.fstat(fd)
            second=os.fstat(again)
            if (descriptor_mount_id(again)!=mid or
                (first.st_dev,first.st_ino)!=(second.st_dev,second.st_ino) or
                not os.fstatvfs(again).f_flag & os.ST_RDONLY or
                mount_rows(path)!=before or descriptor_mount_id(fd)!=mid):
                raise ValueError('effective input mount changed: '+str(path))
            if not os.statvfs(path).f_flag & os.ST_RDONLY:
                raise ValueError('input mount path is writable: '+str(path))
        finally:
            os.close(again)
        return row
    finally:
        os.close(fd)


def mounted(path):
    return mount_record(path) is not None


def empty(path):
    real_directory(path)
    if mounted(path) or any(path.iterdir()):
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
    if not mounted(lower) or not os.statvfs(lower).f_flag & os.ST_RDONLY:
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
        try:
            remaining(deadline)
            # Reserve actual outer filesystem blocks before exposing an ext4
            # upper layer. A sparse logical size is not a disk reservation.
            os.posix_fallocate(fd,0,size)
            os.fsync(fd)
            remaining(deadline)
        finally:
            os.close(fd)
        # mkfs discard can punch holes in an otherwise reserved image.
        run(deadline,'mkfs.ext4','-q','-F','-E',
            'nodiscard,lazy_itable_init=0,lazy_journal_init=0',str(image))
        allocated_image(image,size)
        remaining(deadline)
    except BaseException:
        image.unlink()
        raise


def image_check(image,size):
    size_ok(size)
    st=image.lstat()
    if image.resolve(strict=True)!=image or not stat.S_ISREG(st.st_mode) or st.st_size!=size or st.st_nlink!=1:
        raise ValueError('layer image size/type/identity mismatch')


def allocated_image(image,size):
    """Require actual block allocation, not a sparse logical file length."""
    image_check(image,size)
    if image.stat().st_blocks*512<size:
        raise ValueError('fixed layer backing blocks are not fully reserved')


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
            (backing/'companions').mkdir(mode=0o700)
        for path in (backing/'upper',backing/'work',backing/'companions'):
            real_directory(path)
        # Index copied-up lower hardlinks. Require the original lower's
        # stable filesystem identity on remount; a kernel rejection is a
        # recovery failure, not permission to disable the index.
        # Never enable redirect/metacopy or NFS export.
        opts='lowerdir='+str(lower)+',upperdir='+str(backing/'upper')+',workdir='+str(backing/'work')+',index=on,redirect_dir=nofollow,metacopy=off,nfs_export=off,nodev,nosuid'
        run(deadline,'mount','-t','overlay','overlay','-o',opts,str(merged))
        if not mounted(merged):
            raise ValueError('actual overlay mount not present')
    except BaseException:
        # Never force/lazy unmount: an ambiguous mount rejects whole guest.
        run(deadline,'umount',str(backing))
        raise


def overlay_defaults():
    # Linux ovl_show_options reports differences from module defaults,
    # not all effective options. Read the actual exclusive guest kernel.
    root=Path('/sys/module/overlay/parameters')
    def flag(name):
        raw=(root/name).read_bytes().strip()
        if raw not in (b'Y',b'N'):
            raise ValueError('unknown overlay kernel parameter: '+name)
        return raw==b'Y'
    redirect=flag('redirect_dir')
    follow=flag('redirect_always_follow')
    return {b'index':b'on' if flag('index') else b'off',
            b'redirect_dir':b'on' if redirect else b'follow' if follow else b'nofollow',
            b'metacopy':b'on' if flag('metacopy') else b'off',
            b'nfs_export':b'on' if flag('nfs_export') else b'off'}


def verify_overlay_options(raw,lower,upper,work,defaults):
    """Verify effective options; omitted options are NOT assumed safe."""
    options={}
    for item in raw.split(b','):
        key,sep,value=item.partition(b'=')
        if key in options or not key:
            raise ValueError('duplicate or empty overlay mount option')
        options[key]=value if sep else None
    for key,path in ((b'lowerdir',lower),(b'upperdir',upper),(b'workdir',work)):
        if options.get(key)!=os.fsencode(path):
            raise ValueError('overlay mount source differs')
    required={b'index':b'on',b'redirect_dir':b'nofollow',
              b'metacopy':b'off',b'nfs_export':b'off'}
    if set(defaults)!=set(required):
        raise ValueError('incomplete overlay kernel defaults')
    for key,value in required.items():
        if options.get(key,defaults[key])!=value:
            raise ValueError('effective overlay semantics differ: '+os.fsdecode(key))
    if b'volatile' in options or b'userxattr' in options:
        raise ValueError('unsupported overlay persistence semantics')


def validate_preparation_layer(lower,image,backing,merged,size,deadline,
                               max_lfs_bytes,max_git_bytes):
    """Capacity for source-only preparation, not compilation admission.

    Require the actual mounted fixed image, exact overlay relationships and
    a separate underlying guest reserve. The ext4 capacity is the hard
    changed-data bound; preparation that cannot fit is rejected.
    """
    allocated_image(image,size)
    for p in (lower,backing,merged,backing/'upper',backing/'work',backing/'companions'):
        real_directory(p)
    nonoverlap(lower,image,backing,merged)
    l=mount_record(lower)
    b=mount_record(backing)
    m=mount_record(merged)
    if (l is None or not os.statvfs(lower).f_flag & os.ST_RDONLY or
        b is None or b[1]!=b'ext4' or not re.fullmatch(rb'/dev/loop[0-9]+',b[2]) or
        m is None or m[1]!=b'overlay'):
        raise ValueError('actual bounded layer mount topology differs')
    backing_file=run(deadline,'losetup','--noheadings','--raw','--output','BACK-FILE',
                     os.fsdecode(b[2])).decode().strip()
    if Path(backing_file)!=image:
        raise ValueError('loop mount is not the exact reserved layer')
    defaults=overlay_defaults()
    verify_overlay_options(m[3],lower,backing/'upper',backing/'work',defaults)
    if overlay_defaults()!=defaults:
        raise ValueError('overlay kernel defaults changed during verification')
    if os.statvfs(merged).f_flag & os.ST_RDONLY:
        raise ValueError('candidate must be writable')
    if (type(max_lfs_bytes) is not int or max_lfs_bytes<=0 or
        type(max_git_bytes) is not int or not 0<=max_git_bytes<=GIB):
        raise ValueError('invalid input reservation')
    # Worst-case import duplicates LFS payloads into object store and worktree.
    # Reserve entire allowed auxiliary staging, Git objects and metadata.
    required=2*max_lfs_bytes+max_git_bytes+4*GIB+128*MIB
    f=os.statvfs(backing)
    g=os.statvfs(image.parent)
    if f.f_bavail*f.f_frsize<required:
        raise ValueError('bounded upper filesystem cannot reserve inputs')
    # Existing 84 GiB non-overlay reserve is retained outside the fixed
    # preparation layer. It is not an assertion of compile capacity.
    if g.f_bavail*g.f_frsize<84*GIB:
        raise ValueError('underlying guest resume reserve missing')
    print('BOUNDED_SOURCE_LAYER_CAPACITY_PASS bytes='+str(size)+' input_reserve='+str(required),flush=True)


def detach(backing,merged,image,size,deadline):
    # The orchestrator must terminate and verify every producer process first.
    if not mounted(merged) or not mounted(backing):
        raise ValueError('expected actual mounted layer absent')
    run(deadline,'sync','-f',str(merged))
    run(deadline,'umount',str(merged))
    run(deadline,'sync','-f',str(backing))
    run(deadline,'umount',str(backing))
    if mounted(merged) or mounted(backing):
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


def publish_detached(mount,generation,ident,image,size,limits,commit_seconds,deadline):
    """Persist only the detached layer using a scoped exclusive writer.

    Controller must keep this mount inaccessible to producer processes,
    enforce provider hard deadline and independently authenticate every
    remote chunk after commit. No success or compile admission from sync.
    """
    from modal_checkpoint_transport import CHUNK, MANIFEST_CAP
    limits.validate()
    identity(ident)
    if limits.payload!=size or limits.expanded!=size:
        raise ValueError('layer reservation does not match fixed image')
    if type(commit_seconds) is not int or not 0<commit_seconds<limits.publish_seconds:
        raise ValueError('explicit layer commit window required')
    real_directory(mount)
    if not mounted(mount) or os.statvfs(mount).f_flag & os.ST_RDONLY:
        raise ValueError('exclusive writable scoped checkpoint mount required')
    nonoverlap(mount,image)
    # A detached image must not have any loop attachment in this guest.
    if run(deadline,'losetup','-j',str(image)).strip():
        raise ValueError('layer image still attached')
    run(deadline,'e2fsck','-fn',str(image))
    end=min(deadline,monotonic()+limits.publish_seconds)
    # The reservation already includes full publish/readback rate evidence.
    # Reserve commit time inside the same absolute deadline.
    from dataclasses import replace
    replace(limits,publish_seconds=limits.publish_seconds-commit_seconds).validate()
    if os.statvfs(mount).f_bavail*os.statvfs(mount).f_frsize<limits.remote_bytes:
        raise ValueError('actual scoped storage headroom insufficient')
    with ScopedMountStore(mount,generation,limits.remote_bytes) as store:
        seal=capture(store,generation,ident,image,size,limits.remote_bytes,end-commit_seconds)
    run(end,'sync',str(mount))
    remaining(end)
    return seal


def verify_remote_layer(store,generation,ident,seal,size,deadline):
    """Independent full readback of the sealed layer, no source copy."""
    size_ok(size)
    h=hashlib.sha256()
    count=0
    for block in verified_chunks(DeadlineStore(store,deadline),generation,ident,seal,size):
        count+=len(block)
        h.update(block)
    if count!=size or h.hexdigest()!=ident['prepared_source_sha256']:
        raise ValueError('persistent changed-layer readback mismatch')
    return count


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
        allocated_image(image,size)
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
