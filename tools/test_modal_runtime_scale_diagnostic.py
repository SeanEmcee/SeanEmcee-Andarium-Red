"""Credential-free workload-count diagnostic; not Android preparation.

Call the unchanged owning source against independent disposable Git metadata
and worktrees at the original manifest project count. Measure a bounded
read-only comparison without adopting it into production. No provider SDK,
network, donor transfers, owner records, or launch authority.
"""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import hashlib
import os
from pathlib import Path
import random
import shutil
import subprocess
import tempfile
from time import monotonic
from modal_offline_repo import Guard,required_blobs,verify_lfs
from modal_restored_base_verify import verify_projects
from modal_compact_layer import capture
from modal_compact_topology import CompactCapacity
from modal_compact_completion import SIXTH_GEN
from modal_checkpoint_transport import PINS
from modal_isolated_prepare import KERNEL_SHA
from modal_changed_layer import MIB,GIB,hash_image

COUNT=1239
LFS_COUNT=4
PAYLOAD_SIZE=64*1024

def git(path,*args):
    return subprocess.check_output(['git','-C',str(path),*args],
        env=Guard(60,1).env,stdin=subprocess.DEVNULL,timeout=30)

def template(root,lfs):
    root.mkdir()
    git(root,'init','--template=','-q')
    git(root,'config','user.name','Local runtime fixture')
    git(root,'config','user.email','fixture@example.invalid')
    for n in range(32):
        (root/('file-%03d'%n)).write_bytes(('fixture-content-%03d'%n).encode())
    if lfs:
        git(root,'lfs','install','--local')
        git(root,'lfs','track','*.bin')
        (root/'payload.bin').write_bytes(b'local-lfs-payload'*(PAYLOAD_SIZE//17)+b'x'*(PAYLOAD_SIZE%17))
        assert (root/'payload.bin').stat().st_size==PAYLOAD_SIZE
    git(root,'add','--all')
    git(root,'commit','-q','-m','Local fixture')
    return git(root,'rev-parse','HEAD').decode().strip()

def bounded(items,fn,workers):
    if workers==1:
        return [fn(x) for x in items]
    # Read-only comparison only. At most four operations in flight.
    # Production serial donor delivery, LFS accounting and sync stay intact.
    out=[]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for off in range(0,len(items),workers):
            out.extend(pool.map(fn,items[off:off+workers]))
    return out

def timed(label,fn):
    start=monotonic()
    result=fn()
    elapsed=monotonic()-start
    print('RUNTIME_SCALE_'+label+' elapsed_seconds=%.6f'%elapsed,flush=True)
    return result,elapsed

def project_count():
    with tempfile.TemporaryDirectory(prefix='andarium-project-count-') as td:
        tmp=Path(td).resolve()
        plain=tmp/'plain';large=tmp/'lfs'
        revisions={False:template(plain,False),True:template(large,True)}
        aosp=tmp/'aosp';aosp.mkdir()
        projects=aosp/'.repo/projects';projects.mkdir(parents=True)
        expected={}
        for n in range(COUNT):
            name='project-%04d'%n
            is_lfs=n<LFS_COUNT
            src=large if is_lfs else plain
            worktree=aosp/name
            metadata=projects/(name+'.git')
            shutil.copytree(src/'.git',metadata)
            shutil.copytree(src,worktree,ignore=shutil.ignore_patterns('.git'))
            (worktree/'.git').write_text('gitdir: '+str(metadata)+'\n')
            expected[name]=revisions[is_lfs]
        items=list(expected.items())
        identities,_=timed('PINNED_PROJECT_IDENTITIES',lambda:verify_projects(aosp,expected,timeout=180))
        assert identities==COUNT
        def inventory(workers):
            g=Guard(180,1)
            def one(item):
                name,rev=item
                found,missing=required_blobs(g,aosp,name,rev)
                if missing:raise ValueError('unexpected missing fixture blob')
                return name,sorted(found.items())
            return bounded(items,one,workers)
        serial,s=timed('INVENTORY_SERIAL',lambda:inventory(1))
        parallel,p=timed('INVENTORY_FOUR_READERS',lambda:inventory(4))
        assert serial==parallel and len(serial)==COUNT
        blobs=sum(len(x[1]) for x in serial)
        print('RUNTIME_SCALE_INVENTORY_EQUIVALENT projects=%d blob_entries=%d serial_over_parallel=%.4f'%(COUNT,blobs,s/p),flush=True)
        def clean(workers):
            g=Guard(180,1)
            def one(item):
                name,_=item
                if g.git(aosp/name,'status','--porcelain','--untracked-files=normal'):
                    raise ValueError('dirty source project: '+name)
                return name
            return bounded(items,one,workers)
        serial,s=timed('CLEANLINESS_SERIAL',lambda:clean(1))
        parallel,p=timed('CLEANLINESS_FOUR_READERS',lambda:clean(4))
        assert serial==parallel==list(expected)
        print('RUNTIME_SCALE_CLEANLINESS_EQUIVALENT projects=%d serial_over_parallel=%.4f'%(COUNT,s/p),flush=True)
        # Real Git LFS commands and payload checks for every fixture project.
        # No assumption that LFS exists only where .lfsconfig is present.
        def scan():
            g=Guard(180,16*MIB)
            count=sum(verify_lfs(g,aosp/name,materialize=True) for name in expected)
            assert count==g.files==LFS_COUNT and g.bytes==LFS_COUNT*PAYLOAD_SIZE
            return count
        timed('ALL_PROJECT_LFS_SCAN',scan)
        # Prove failure detection of the read-only comparison at the tail.
        target=aosp/items[-1][0]/'untracked.txt';target.write_text('dirty')
        for workers in (1,4):
            try:clean(workers)
            except ValueError as exc:assert 'dirty source project:' in str(exc)
            else:raise AssertionError('dirty tail accepted')
        target.unlink()
        print('RUNTIME_SCALE_DIRTY_TAIL_REJECTED; NO_PROVIDER_ACCESS',flush=True)

def checkpoint_boundary():
    # A small high-entropy disposable input demonstrates the actual encoder's
    # hard 224 MiB ceiling and zero publication on overflow. This is not the
    # unknown prepared Android image and supplies no production size bound.
    with tempfile.TemporaryDirectory(prefix='andarium-capacity-boundary-') as td:
        root=Path(td).resolve();scratch=root/'scratch';scratch.mkdir()
        image=root/'input.img';size=256*MIB;cap=224*MIB
        rng=random.Random(674)
        with image.open('wb') as f:
            for _ in range(225):f.write(rng.randbytes(MIB))
            f.truncate(size)
        ident=PINS|{'phase':'source-prepared','prepared_source_sha256':hash_image(image,size,monotonic()+45),
                    'kernel_sha256':KERNEL_SHA,'toolchain_sha256':'b'*64}
        plan=CompactCapacity(cap,146*GIB,0,0,0).validate()
        class NoPublication:
            def __getattr__(self,name):raise AssertionError('over-cap image attempted store operation: '+name)
        start=monotonic()
        try:capture(NoPublication(),SIXTH_GEN,ident,image,size,cap,plan.remote_bytes,start+90,scratch=scratch)
        except ValueError as exc:assert str(exc)=='compact image exceeds reserved payload',str(exc)
        else:raise AssertionError('over-cap image accepted')
        print('RUNTIME_SCALE_INCOMPRESSIBLE_225MIB_REJECTED_BEFORE_PUBLICATION elapsed_seconds=%.3f'%(monotonic()-start),flush=True)

if __name__=='__main__':
    project_count()
    checkpoint_boundary()
    print('RUNTIME_PROJECT_COUNT_DIAGNOSTIC_PASS; SYNTHETIC_LOCAL_ONLY; NOT_ANDROID_PREPARATION_OR_LAUNCH_AUTHORITY',flush=True)
