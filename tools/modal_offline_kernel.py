"""Bounded, offline host and kernel inputs for an exclusive disposable builder.

Acquisition happens elsewhere using signed Debian repositories and the
independently pinned public kernel release. A receipt from that acquisition
must be supplied independently of the donor. No Modal calls, no launch,
no package repository changes on the receiving host, no network fallback.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile

from modal_offline_repo import Guard, real_directory, check_git_root, KERNARIUM
from modal_auxiliary_pack import rename_exclusive

KERNEL_CAP=128*1024**2
KERNEL_EXPANDED_CAP=512*1024**2
KERNEL_SHA='69bd28b45746a09c7b52dfd0fcc9ce728a7b20d3cf9817fe78cbd29afa7cd166'
KERNEL_NAME='android-6.18-arm64-4k-20261119-6.18.60-ca1'


def sha_file(path,limit,guard):
    if path.is_symlink() or path.resolve(strict=True)!=path:
        raise ValueError('redirected input file')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as f:
        before=os.fstat(f.fileno())
        if not stat.S_ISREG(before.st_mode) or not 0<before.st_size<=limit:
            raise ValueError('file size or type outside reservation')
        h=hashlib.sha256()
        size=0
        while True:
            guard.remaining()
            block=f.read(min(1024**2,limit-size+1))
            if not block:
                break
            size+=len(block)
            if size>limit:
                raise ValueError('file exceeds reservation')
            h.update(block)
        after=os.fstat(f.fileno())
        if size!=before.st_size or (before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_size,after.st_mtime_ns,after.st_ctime_ns):
            raise ValueError('input changed during verification')
        return size,h.hexdigest()


def install_kernel(archive,dest,kernarium,seconds):
    guard=Guard(seconds,1)
    real_directory(dest.parent)
    if dest.name!=KERNEL_NAME:
        raise ValueError('kernel destination must preserve pinned artifact basename')
    real_directory(kernarium)
    check_git_root(guard,kernarium,kernarium,KERNARIUM)
    if dest.exists() or dest.is_symlink():
        raise FileExistsError('kernel destination already exists')
    if sha_file(archive,KERNEL_CAP,guard)[1]!=KERNEL_SHA:
        raise ValueError('kernel source-pinned archive digest mismatch')
    # Use the same pinned root and size bound as the original downloader.
    # Stage only regular files, with no links, traversal or duplicate entries.
    if shutil.disk_usage(dest.parent).free<KERNEL_EXPANDED_CAP+1024**2:
        raise ValueError('insufficient kernel staging reserve')
    stage=Path(tempfile.mkdtemp(prefix='.andarium-kernel-',dir=dest.parent))
    root=stage/KERNEL_NAME
    root.mkdir()
    count=0
    total=0
    seen=set()
    try:
        with tarfile.open(archive,'r:gz') as tar:
            for m in tar:
                guard.remaining()
                p=PurePosixPath(m.name)
                if (p.is_absolute() or not p.parts or p.parts[0]!=KERNEL_NAME or
                    '..' in p.parts or p in seen or len(seen)>=4096 or
                    m.sparse is not None or any(k.startswith(('GNU.sparse','SCHILY.xattr','SCHILY.acl')) for k in m.pax_headers)):
                    raise ValueError('invalid kernel archive entry')
                seen.add(p)
                target=stage.joinpath(*p.parts)
                if m.isdir():
                    target.mkdir(parents=True,exist_ok=True)
                    continue
                if not m.isreg() or len(p.parts)<2 or not 0<=m.size<=KERNEL_EXPANDED_CAP-total:
                    raise ValueError('unsupported or oversized kernel archive entry')
                target.parent.mkdir(parents=True,exist_ok=True)
                with tar.extractfile(m) as inp,target.open('xb') as out:
                    left=m.size
                    while left:
                        guard.remaining()
                        chunk=inp.read(min(1024**2,left))
                        if not chunk or out.write(chunk)!=len(chunk):
                            raise OSError('short kernel archive read or write')
                        left-=len(chunk)
                total+=m.size
                count+=1
        if not count or sha_file(archive,KERNEL_CAP,guard)[1]!=KERNEL_SHA:
            raise ValueError('empty or unstable kernel archive')
        common=kernarium/'kernel/common'
        verifier=common/'artifacts/verify-kernel-artifact.py'
        abi=common/'abi/identity.env'
        # Preserve both original producer verifier invocations verbatim in
        # semantics, on the actual staged artifact before publication.
        guard.run(kernarium,'python3','-B',str(verifier),'--artifact',str(root),
                  '--common-root',str(common),'--kernel-metadata',
                  str(kernarium/'kernel/mainline-6.18/patches/metadata.env'),
                  '--abi-metadata',str(abi))
        guard.run(kernarium,'python3','-B',str(verifier),'--artifact',str(root),
                  '--common-root',str(common),'--abi-metadata',str(abi),
                  '--compatible','--expected-family','android-6.18',
                  '--expected-slice','arm64','--expected-release-series','6.18',
                  '--descriptor',str(kernarium/'kernel/mainline-6.18/artifacts/accepted-android-4k.env'))
        guard.remaining()
        rename_exclusive(root,dest)
        print('ACTUAL_OFFLINE_PINNED_KERNEL_DELIVERY_PASS files='+str(count)+' bytes='+str(total),flush=True)
    finally:
        shutil.rmtree(stage)


if __name__=='__main__':
    p=argparse.ArgumentParser(description='Deliver exact pinned kernel from a local archive without network.')
    p.add_argument('--archive',type=Path,required=True)
    p.add_argument('--destination',type=Path,required=True)
    p.add_argument('--kernarium',type=Path,required=True)
    p.add_argument('--seconds',type=int,required=True)
    a=p.parse_args()
    install_kernel(a.archive,a.destination,a.kernarium,a.seconds)
