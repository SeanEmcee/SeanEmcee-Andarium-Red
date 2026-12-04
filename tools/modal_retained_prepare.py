"""Consume the exact successfully published dependency generation.

Read-only remote receipt reconciliation and a guest-only original producer
entry point. Neither path allocates a VM, writes a provider Volume, changes
billing, fetches sources, creates a checkpoint image or admits compilation.
The external executor must enforce an exclusive disposable network-blocked
guest, independently verified persistence reservation and a hard deadline.
"""
import argparse
from decimal import Decimal
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import stat
import subprocess

from modal_dependency_ingress import (
    PREFIX, PINS, TOTAL_CAP, META_CAP, HOST_SEAL, HOST_BYTES, DEB, HEX, encode)
from modal_existing_input_evidence import MANIFEST, CAP, pins, read_bounded
from modal_offline_repo import Guard, real_directory, check_git_root, read_bounded_file
from modal_offline_kernel import KERNEL_SHA, install_kernel
from modal_offline_producer import execute, AOSP
from modal_vm_qualification import VOLUME, inspect_provider

GENERATION='20261204-direct-inputs-once'
ROOT=PREFIX+GENERATION+'/'
SEAL='9eaa65f2bef422635354d584902f148ae089b30d219310491adca05421046419'
AUX_SEAL='95542e0b9920a4d73a0e8b915a77a8ce56c0e108758e39d05b2bee6b67285a35'
AUX_BYTES=717680640
KERNEL_BYTES=11332547
HOST_MANIFEST_BYTES=10068
PAYLOAD_BYTES=896191943
FILE_COUNT=95
GIB=1024**3


def verify_receipts(read):
    raw=read('manifest.json',META_CAP)
    if hashlib.sha256(raw).hexdigest()!=SEAL:
        raise ValueError('independent published generation seal mismatch')
    obj=json.loads(raw)
    if (set(obj)!={'schema','pins','files','payload_bytes'} or
        obj['schema']!=1 or obj['pins']!=PINS or
        obj['payload_bytes']!=PAYLOAD_BYTES or encode(obj)!=raw):
        raise ValueError('published dependency identity mismatch')
    attempt=read('attempt.json',4096)
    expected={'schema':1,'pins':PINS,'generation':GENERATION,
              'receipt_sha256':SEAL,'reservation':TOTAL_CAP}
    if attempt!=encode(expected):
        raise ValueError('exclusive ingress attempt receipt mismatch')
    host=read('host/manifest.txt',META_CAP)
    if len(host)!=HOST_MANIFEST_BYTES or hashlib.sha256(host).hexdigest()!=HOST_SEAL:
        raise ValueError('independent qualified host receipt mismatch')
    lines=host.decode('ascii').splitlines()
    header=lines[0].split()
    if len(header)!=3 or header[0]!='andarium-host-v1' or not HEX.fullmatch(header[1]) or header[2]!=str(HOST_BYTES):
        raise ValueError('invalid qualified host baseline')
    expected_files={
        'auxiliary.tar':{'bytes':AUX_BYTES,'sha256':AUX_SEAL},
        'kernel.tar.gz':{'bytes':KERNEL_BYTES,'sha256':KERNEL_SHA},
        'host/manifest.txt':{'bytes':HOST_MANIFEST_BYTES,'sha256':HOST_SEAL}}
    host_total=0
    for line in lines[1:]:
        fields=line.split()
        if len(fields)!=3:
            raise ValueError('invalid qualified package row')
        seal,n,name=fields
        key='host/'+name
        if not DEB.fullmatch(name) or key in expected_files or not HEX.fullmatch(seal) or not n.isdigit() or not 0<int(n)<=HOST_BYTES-host_total:
            raise ValueError('invalid or duplicate host package')
        host_total+=int(n)
        expected_files[key]={'bytes':int(n),'sha256':seal}
    if (host_total!=HOST_BYTES or len(expected_files)!=FILE_COUNT or
        sum(v['bytes'] for v in expected_files.values())!=PAYLOAD_BYTES or
        obj['files']!=expected_files):
        raise ValueError('published package inventory differs')
    return expected_files,header[1]


def inspect_remote():
    import modal
    if importlib.metadata.version('modal')!='1.6.4':
        raise ValueError('SDK version drift')
    w=modal.Workspace.from_context()
    w.hydrate()
    if w.name!='seanemcee':
        raise ValueError('workspace mismatch')
    inspect_provider(modal)
    vol=modal.Volume.from_name(VOLUME,environment_name='main',create_if_missing=False)
    pins(read_bounded(vol,MANIFEST,CAP))
    original=json.loads(read_bounded(vol,'andarium-snapshot/snapshot_verified.json',4096))
    if original.get('image_id')!=PINS['snapshot'] or original.get('manifest_projects_verified_before_snapshot')!=1239:
        raise ValueError('original snapshot receipt mismatch')
    files,base=verify_receipts(lambda key,limit:read_bounded(vol,ROOT+key,limit))
    summary=w.billing.summary(cycle='2026-12')
    m,b=summary.metered_cost,summary.billed_cost
    if any(type(v) is not Decimal or not v.is_finite() for v in (m,b)) or m<0 or b!=0 or max(m,Decimal('1.61507752'))+7>30:
        raise ValueError('current spending gate failed')
    print('PUBLISHED_GENERATION_INDEPENDENT_RECEIPTS_PASS='+ROOT,flush=True)
    print('PUBLISHED_MANIFEST_SHA256='+SEAL,flush=True)
    print('PUBLISHED_FILES='+str(len(files))+' PAYLOAD_BYTES='+str(PAYLOAD_BYTES),flush=True)
    print('QUALIFIED_HOST_BASELINE_SHA256='+base,flush=True)
    print('CURRENT_METERED_USD='+str(m)+' CURRENT_BILLED_USD='+str(b),flush=True)
    print('BOUNDED_METADATA_ONLY; PRIOR_COMPLETE_REMOTE_PAYLOAD_READBACK_RETAINED; NO_PROVIDER_WRITES',flush=True)


def inspect_mount(root):
    real_directory(root)
    if not os.statvfs(root).f_flag & os.ST_RDONLY:
        raise ValueError('published generation must be mounted read-only')
    files,base=verify_receipts(lambda key,limit:read_bounded_file(root/key,limit))
    if {p.name for p in root.iterdir()}!={'manifest.json','attempt.json','auxiliary.tar','kernel.tar.gz','host'}:
        raise ValueError('unexpected retained root layout')
    host=real_directory(root/'host')
    if not os.statvfs(host).f_flag & os.ST_RDONLY:
        raise ValueError('host donor is not read-only')
    if {'host/'+p.name for p in host.iterdir()}!={k for k in files if k.startswith('host/')}:
        raise ValueError('unexpected retained package layout')
    for key,item in files.items():
        p=root/key
        st=p.lstat()
        if not stat.S_ISREG(st.st_mode) or p.resolve(strict=True)!=p or st.st_size!=item['bytes']:
            raise ValueError('retained payload size, type or path differs: '+key)
    # Payloads are hashed by original host/kernel/auxiliary consumers at use,
    # not copied or redundantly downloaded here.
    print('RETAINED_MOUNT_RECEIPT_AND_LAYOUT_PASS',flush=True)
    return base


def prepare(root,donor,red,kernarium,kernel,proof,seconds,max_lfs_bytes,max_git_bytes,*,layer=None):
    guard=Guard(seconds,max_lfs_bytes)
    base=inspect_mount(root)
    for path in (donor,red,kernarium,AOSP,kernel.parent,proof.parent):
        real_directory(path)
    if not os.statvfs(donor).f_flag & os.ST_RDONLY:
        raise ValueError('original retained source donor is not read-only')
    if any(a.is_relative_to(b) or b.is_relative_to(a) for a in (root,donor) for b in (AOSP,red,kernarium,kernel,proof)):
        raise ValueError('source/producer overlaps immutable donor')
    if root.is_relative_to(donor) or donor.is_relative_to(root):
        raise ValueError('dependency and original source donors must be separate scoped mounts')
    if any(a.is_relative_to(b) or b.is_relative_to(a)
           for i,a in enumerate((AOSP,red,kernarium,kernel,proof))
           for b in (AOSP,red,kernarium,kernel,proof)[i+1:]):
        raise ValueError('writable candidate paths overlap')
    if any(p.exists() or p.is_symlink() for p in (kernel,proof,AOSP/'.andarium-red-source-checkpoint.json')):
        raise ValueError('existing kernel, proof or prepared source')
    if os.geteuid()!=0 or os.uname().machine!='x86_64':
        raise ValueError('exclusive root x86_64 guest required')
    # Existing root image contains preinstalled packages; do not assume
    # it matches the independently qualified clean Debian base.
    raw=guard.run(Path('/'),'dpkg-query','-W','-f=${Package}\t${Version}\t${Architecture}\t${db:Status-Abbrev}\n')
    actual=hashlib.sha256(b'\n'.join(sorted(raw.splitlines()))+b'\n').hexdigest()
    if actual!=base:
        raise ValueError('actual Modal root package baseline differs; no mutation admitted')
    check_git_root(guard,red,red,PINS['red'])
    check_git_root(guard,kernarium,kernarium,PINS['kernarium'])
    if os.statvfs(AOSP).f_flag & os.ST_RDONLY:
        raise ValueError('exclusive candidate mount must be writable')
    if type(max_git_bytes) is not int or not 0<=max_git_bytes<=GIB:
        raise ValueError('invalid Git import reservation')
    if layer is None:
        fs=os.statvfs(AOSP)
        if fs.f_bavail*fs.f_frsize<84*GIB+max_lfs_bytes+max_git_bytes:
            raise ValueError('insufficient candidate headroom')
    else:
        from modal_changed_layer import validate_preparation_layer
        lower,image,backing,size=layer
        companions=real_directory(backing/'companions')
        if (red,kernarium,kernel,proof)!=(companions/'producer',companions/'Kernarium',
                                           companions/'kernel',companions/'proof'):
            raise ValueError('all mutable companion roots must be inside sealed layer')
        validate_preparation_layer(lower,image,backing,AOSP,size,guard.deadline,
                                   max_lfs_bytes,max_git_bytes)
    # Do not call this entry point before independent persistence admission.
    # All subprocesses and nested owners share the one absolute time budget.
    here=Path(__file__).resolve(strict=True).parent
    subprocess.run(['bash',str(here/'modal_offline_host.sh'),str(root/'host'),HOST_SEAL],
                   cwd='/',check=True,stdin=subprocess.DEVNULL,timeout=guard.remaining())
    install_kernel(root/'kernel.tar.gz',kernel,kernarium,int(guard.remaining()))
    execute(red,kernarium,AOSP,kernel,proof,root/'auxiliary.tar',AUX_SEAL,AUX_BYTES,
            int(guard.remaining()),max_lfs_bytes,donor,'retained-worktree',max_git_bytes)
    guard.remaining()
    print('RETAINED_INPUTS_ORIGINAL_SOURCE_PRODUCER_PASS; NO_PERSISTENCE_OR_COMPILE_ADMISSION',flush=True)
    if layer is not None:
        # Exact producer has exited successfully. Persist its mutable companion
        # roots alongside AOSP, including the independently verified kernel.
        # Record actual host package inventory for later exact recovery comparison.
        from modal_checkpoint_stage import check_prepared
        from modal_changed_layer import detach, hash_image
        check_prepared(AOSP.parent,phase='source-prepared')
        package_state=guard.run(Path('/'),'dpkg-query','-W',
                                '-f=${Package}\t${Version}\t${Architecture}\t${db:Status-Abbrev}\n')
        host_seal=hashlib.sha256(b'\n'.join(sorted(package_state.splitlines()))+b'\n').hexdigest()
        local=companions/'prepared-inputs.json'
        with local.open('xb') as f:
            f.write(encode({'schema':1,'pins':PINS,'dependency_seal':SEAL,
                            'host_package_state_sha256':host_seal,'kernel_archive_sha256':KERNEL_SHA}))
            f.flush()
            os.fsync(f.fileno())
        detach(backing,AOSP,image,size,guard.deadline)
        seal=hash_image(image,size,guard.deadline)
        # The external persistence controller consumes this actual identity,
        # never a fabricated marker or inferred host package state.
        from modal_checkpoint_transport import PINS as CHECKPOINT_PINS, identity
        ident=CHECKPOINT_PINS|{'phase':'source-prepared','prepared_source_sha256':seal,
              'kernel_sha256':KERNEL_SHA,'toolchain_sha256':host_seal}
        identity(ident)
        print('PREPARED_CHANGED_LAYER_IDENTITY='+encode(ident).decode().strip(),flush=True)
        print('PREPARED_CHANGED_LAYER_DETACHED_SHA256='+seal,flush=True)
        print('PREPARED_CHANGED_LAYER_BYTES='+str(size),flush=True)
        print('NO_REMOTE_PERSISTENCE_OR_COMPILE_ADMISSION',flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--inspect-remote',action='store_true')
    p.add_argument('--verify-mount',type=Path)
    p.add_argument('--prepare',type=Path)
    for key in ('donor','red','kernarium','kernel','proof'):
        p.add_argument('--'+key,type=Path)
    p.add_argument('--seconds',type=int)
    p.add_argument('--max-lfs-bytes',type=int)
    p.add_argument('--max-git-bytes',type=int)
    for key in ('layer-lower','layer-image','layer-backing'):
        p.add_argument('--'+key,type=Path)
    p.add_argument('--layer-bytes',type=int)
    a=p.parse_args()
    if sum(x is not None and x is not False for x in (a.inspect_remote,a.verify_mount,a.prepare))!=1:
        p.error('exactly one operation required')
    if a.inspect_remote:
        inspect_remote()
    elif a.verify_mount:
        inspect_mount(a.verify_mount)
    elif all(x is not None for x in (a.donor,a.red,a.kernarium,a.kernel,a.proof,a.seconds,a.max_lfs_bytes,a.max_git_bytes)):
        parts=(a.layer_lower,a.layer_image,a.layer_backing,a.layer_bytes)
        if any(v is not None for v in parts) and not all(v is not None for v in parts):
            p.error('all fixed layer arguments required')
        prepare(a.prepare,a.donor,a.red,a.kernarium,a.kernel,a.proof,a.seconds,a.max_lfs_bytes,a.max_git_bytes,
                layer=parts if all(v is not None for v in parts) else None)
    else:
        p.error('explicit absolute candidate and bounded input arguments required')
