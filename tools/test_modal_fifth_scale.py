"""Local scale evidence only; no provider, production source or authorization."""
from pathlib import Path
from time import monotonic
import hashlib
import os
import subprocess
import tempfile

from modal_offline_repo import Guard,required_blobs,MAX_REPORT
from modal_changed_layer import allocate,hash_image,GIB,MIB
from modal_compact_topology import CompactCapacity
from modal_checkpoint_transport import PINS,ScopedMountStore,prefix
from modal_compact_completion import FIFTH_GEN,FAILED_COMPACT_GENERATIONS
from modal_isolated_prepare import KERNEL_SHA
from modal_compact_layer import capture,verify,recover

def large_unique():
    with tempfile.TemporaryDirectory(prefix='andarium-unique-tree-') as td:
        root=Path(td).resolve()
        path='external/scale-fixture'
        gitdir=root/'.repo/projects'/(path+'.git')
        gitdir.parent.mkdir(parents=True)
        subprocess.run(['git','init','--bare','-q',str(gitdir)],check=True,timeout=10)
        args=['git','--git-dir='+str(gitdir)]
        count=100001
        # Generate actual Git blobs, with unique content and long paths.
        # No untrusted source retrieval, external network or provider writes.
        with tempfile.TemporaryFile() as stream:
            for n in range(count):
                raw=('scale-blob-'+str(n)).encode()
                stream.write(b'blob\nmark :'+str(n+1).encode()+b'\ndata '+str(len(raw)).encode()+b'\n'+raw+b'\n')
            stream.write(b'commit refs/heads/fixture\ncommitter Fixture <fixture@example.invalid> 1 +0000\ndata 4\ntest\n')
            for n in range(count):
                name=('path_'+str(n).zfill(6)+'_'+'x'*80).encode()
                stream.write(b'M 100644 :'+str(n+1).encode()+b' '+name+b'\n')
            stream.write(b'\ndone\n')
            stream.seek(0)
            subprocess.run([*args,'fast-import','--quiet'],stdin=stream,check=True,timeout=90)
        rev=subprocess.check_output([*args,'rev-parse','refs/heads/fixture'],timeout=10).decode().strip()
        start=monotonic()
        found,missing=required_blobs(Guard(60,1),root,path,rev)
        expected={hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest():len(raw)
                  for n in range(count) for raw in [('scale-blob-'+str(n)).encode()]}
        assert not missing and found==expected
        assert count*(40+80+20)>MAX_REPORT
        print('ACTUAL_100001_UNIQUE_GIT_BLOB_INVENTORY_PASS elapsed_seconds=%.3f'%(monotonic()-start),flush=True)

class Reader:
    def __init__(self,root):self.root=root
    def read(self,path):
        assert path.startswith(prefix(FIFTH_GEN))
        with (self.root/path.rsplit('/',1)[-1]).open('rb') as f:
            while block:=f.read(MIB):yield block

def full_layer():
    size=8*GIB
    cap=224*MIB
    plan=CompactCapacity(cap,146*GIB,0,0,0).validate()
    assert FIFTH_GEN not in FAILED_COMPACT_GENERATIONS
    with tempfile.TemporaryDirectory(prefix='andarium-full-layer-') as td:
        root=Path(td).resolve()
        store=root/'store';store.mkdir()
        scratch=root/'scratch';scratch.mkdir()
        image=root/'original.ext4'
        allocate(image,size,monotonic()+60)
        # Real ext4 with both compressible and incompressible file content.
        # It deliberately does not model the unknown production upper layer.
        payload=root/'payload'
        with payload.open('wb') as f:
            for _ in range(32):f.write(os.urandom(MIB))
        subprocess.run(['debugfs','-w','-R','write '+str(payload)+' /scale-fixture',str(image)],
                       check=True,timeout=30,stdout=subprocess.DEVNULL)
        digest=hash_image(image,size,monotonic()+90)
        ident=PINS|{'phase':'source-prepared','prepared_source_sha256':digest,
                    'kernel_sha256':KERNEL_SHA,'toolchain_sha256':'b'*64}
        start=monotonic()
        with ScopedMountStore(store,FIFTH_GEN,plan.remote_bytes) as writer:
            seal,count=capture(writer,FIFTH_GEN,ident,image,size,cap,plan.remote_bytes,start+120,scratch=scratch)
        assert 0<count<=cap
        print('ACTUAL_8GIB_LOCAL_COMPACT_CAPTURE_PASS encoded_bytes=%d elapsed_seconds=%.3f'%(count,monotonic()-start),flush=True)
        # Separate reader after writer closure; local filesystem only.
        start=monotonic()
        assert verify(Reader(store),FIFTH_GEN,ident,seal,size,cap,start+180)==count
        print('ACTUAL_8GIB_LOCAL_INDEPENDENT_VERIFY_PASS elapsed_seconds=%.3f'%(monotonic()-start),flush=True)
        # Reclaim only disposable fixture space before allocating restore.
        image.unlink()
        start=monotonic()
        restored=root/'restored.ext4'
        assert recover(Reader(store),FIFTH_GEN,ident,seal,restored,size,cap,start+180,expected_count=count)==count
        print('ACTUAL_8GIB_LOCAL_RESTORE_PASS elapsed_seconds=%.3f'%(monotonic()-start),flush=True)

if __name__=='__main__':
    large_unique()
    full_layer()
    print('FIFTH_LOCAL_SCALE_AND_PERSISTENCE_PASS; NO_PROVIDER_ACCESS; NOT_ANDROID_PREPARATION',flush=True)
