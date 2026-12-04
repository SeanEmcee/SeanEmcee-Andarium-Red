"""New compact C2 exact duplicate elimination; no provider access."""
from decimal import Decimal
import hashlib
import io
import json
from pathlib import Path
import os
import struct
import subprocess
import tempfile
from time import monotonic
from types import SimpleNamespace as NS

import modal_compact_layer as c
from modal_changed_layer import allocate,hash_image
from modal_compact_topology import CompactCapacity
from modal_checkpoint_transport import PINS,ScopedMountStore,prefix
from modal_compact_completion import attempt_receipt
from modal_dependency_ingress import encode
from modal_isolated_prepare import verify_recovery_receipts,KERNEL_SHA
import modal_compact_provider as provider
import modal_compact_execution as execution

M=1024**2
G=1024**3
SIZE=64*M
CAP=8*M
GEN='layer-compact-dedup-fixture'
LEGACY='layer-compact-legacy-fixture'
PLAN=CompactCapacity(CAP,146*G,0,0,0)
SOURCE='d'*40

def reject(fn,kind=ValueError):
    try:fn()
    except kind:return
    raise AssertionError('unsafe reference or format accepted')

class Reader:
    def __init__(self,root):self.root=root
    def read(self,path):
        with (self.root/path.rsplit('/',1)[-1]).open('rb') as f:
            while b:=f.read(65536):yield b

def receipts(generation,ident,seal,count):
    a=attempt_receipt(SOURCE,generation,SIZE,PLAN,1200,Decimal('1.33603200'))
    r={'generation':generation,'identity':ident,'manifest_sha256':seal,
       'verified_bytes':SIZE,'source_restore_verified':False,
       'format':c.format_for_generation(generation),'encoded_cap':CAP,'encoded_bytes':count}
    def proof(result):
        b=encode(result)
        return {'source':SOURCE,'attempt':a,'result':b,'attempt_sha256':hashlib.sha256(a).hexdigest(),
            'result_sha256':hashlib.sha256(b).hexdigest()}
    assert json.loads(a)['format']==r['format']
    assert verify_recovery_receipts(generation,ident,seal,SIZE,proof(r),compact_cap=CAP)
    reject(lambda:verify_recovery_receipts(generation,ident,seal,SIZE,proof(r|{'format':'ANDLAYER-C1' if r['format']=='ANDLAYER-C2' else 'ANDLAYER-C2'}),compact_cap=CAP))

def main():
    assert provider.GEN==execution.GEN and c.format_for_generation(provider.GEN)=='ANDLAYER-C2'
    with tempfile.TemporaryDirectory() as td:
        root=Path(td).resolve()
        for name in ('scratch','store','overflow'):(root/name).mkdir()
        end=monotonic()+100
        # Real ext4 data: an intentionally repetitive high-entropy file.
        # This is a codec stress fixture, NOT actual Android compression.
        image=root/'original.ext4';allocate(image,SIZE,end)
        payload=root/'payload'
        random=os.urandom(M)
        with payload.open('wb') as f:
            for _ in range(32):f.write(random)
        subprocess.run(['debugfs','-w','-R','write '+str(payload)+' /fixture',str(image)],
                       check=True,timeout=15,stdout=subprocess.DEVNULL)
        digest=hash_image(image,SIZE,end)
        ident=PINS|{'phase':'source-prepared','prepared_source_sha256':digest,
                    'kernel_sha256':KERNEL_SHA,'toolchain_sha256':'b'*64}
        with tempfile.TemporaryFile() as old:
            old_count=c.encode_image(image,SIZE,digest,old,SIZE,end)
        assert old_count>CAP
        with ScopedMountStore(root/'store',GEN,PLAN.remote_bytes) as writer:
            seal,count=c.capture(writer,GEN,ident,image,SIZE,CAP,PLAN.remote_bytes,end,scratch=root/'scratch')
        assert 0<count<CAP
        reader=Reader(root/'store')
        restored=root/'restored.ext4'
        assert c.recover(reader,GEN,ident,seal,restored,SIZE,CAP,end,expected_count=count)==count
        assert hash_image(restored,SIZE,end)==digest
        receipts(GEN,ident,seal,count)
        receipts(LEGACY,ident,seal,count)
        # A C2 stream cannot be decoded as C1, nor a C1 stream as C2.
        header=c.DEDUP_MAGIC+struct.pack('>Q',SIZE)
        reject(lambda:c.decode_image(io.BytesIO(header),SIZE,digest,CAP,end))
        for bad in (c.BLOCK+1,c.BLOCK+c.WINDOW+1):
            reject(lambda bad=bad:c.decode_image(io.BytesIO(header+struct.pack('>I',bad)),SIZE,digest,CAP,end,codec='ANDLAYER-C2'))
        # Legacy stream remains decodable (one independent new compatibility
        # check; no rerun of earlier ext4 qualification).
        zero=hashlib.sha256()
        for _ in range(SIZE//M):zero.update(c.ZERO)
        legacy=c.MAGIC+struct.pack('>Q',SIZE)+b'\0'*(4*(SIZE//M))
        assert c.decode_image(io.BytesIO(legacy),SIZE,zero.hexdigest(),CAP,end)==len(legacy)
        reject(lambda:c.decode_image(io.BytesIO(legacy),SIZE,zero.hexdigest(),CAP,end,codec='ANDLAYER-C2'))
        # No assumed compression: unique random blocks must still stop before
        # any immutable store write.
        unique=root/'unique.ext4'
        with unique.open('xb') as f:
            for _ in range(SIZE//M):f.write(os.urandom(M))
        other=ident|{'prepared_source_sha256':hash_image(unique,SIZE,end)}
        with ScopedMountStore(root/'overflow',GEN,PLAN.remote_bytes) as writer:
            reject(lambda:c.capture(writer,GEN,other,unique,SIZE,CAP,PLAN.remote_bytes,end,scratch=root/'scratch'))
        assert not list((root/'overflow').iterdir())
        assert hash_image(image,SIZE,end)==digest
        print('COMPACT_C2_REPEATED_EXT4_BYTES_PASS old_encoded='+str(old_count)+' new_encoded='+str(count)+' logical='+str(SIZE),flush=True)
        print('COMPACT_C2_FORMAT_BINDING_BACK_REFERENCE_AND_CAP_PASS; NO_PROVIDER_ACCESS',flush=True)

if __name__=='__main__':main()
