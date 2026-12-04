"""Real detached ext4 compact roundtrip, immutable transport, bounded failures."""
import hashlib
import io
import os
from pathlib import Path
import struct
import subprocess
import tempfile
from time import monotonic
import zlib

import modal_compact_layer as c
from modal_changed_layer import allocate, hash_image
from modal_checkpoint_transport import PINS, ScopedMountStore, MANIFEST_CAP, CHUNK

SIZE=64*1024**2
CAP=8*1024**2
GEN='layer-compact-kernel-fixture'
RES=CAP+MANIFEST_CAP+4096*((CAP+CHUNK-1)//CHUNK+2)

def reject(fn,kind=ValueError):
    try: fn()
    except kind: return
    raise AssertionError('unsafe operation accepted')

class Reader:
    def __init__(self,root): self.root=root
    def read(self,path):
        with (self.root/path.rsplit('/',1)[-1]).open('rb') as f:
            while b:=f.read(65536): yield b

def main():
    end=monotonic()+100
    with tempfile.TemporaryDirectory(prefix='andarium-compact-') as t:
        root=Path(t).resolve()
        for n in ('scratch','store','overflow'): (root/n).mkdir()
        image=root/'original.ext4'
        allocate(image,SIZE,end)
        payload=root/'payload'
        payload.write_bytes(os.urandom(1024**2))
        subprocess.run(['debugfs','-w','-R','write '+str(payload)+' /fixture',str(image)],check=True,timeout=15,stdout=subprocess.DEVNULL)
        original=hash_image(image,SIZE,end)
        ident=PINS|{'phase':'source-prepared','prepared_source_sha256':original,
                    'kernel_sha256':'a'*64,'toolchain_sha256':'b'*64}
        store=root/'store'
        with ScopedMountStore(store,GEN,RES) as writer:
            seal,count=c.capture(writer,GEN,ident,image,SIZE,CAP,RES,end,scratch=root/'scratch')
        reader=Reader(store)
        assert c.verify(reader,GEN,ident,seal,SIZE,CAP,end)==count
        assert 1024**2<count<CAP
        restored=root/'restored.ext4'
        assert c.recover(reader,GEN,ident,seal,restored,SIZE,CAP,end)==count
        assert hash_image(restored,SIZE,end)==original
        extracted=root/'extracted'
        subprocess.run(['debugfs','-R','dump /fixture '+str(extracted),str(restored)],check=True,timeout=15,stdout=subprocess.DEVNULL)
        assert extracted.read_bytes()==payload.read_bytes()
        reject(lambda:c.recover(reader,GEN,ident,seal,restored,SIZE,CAP,end),FileExistsError)
        assert hash_image(restored,SIZE,end)==original
        reject(lambda:c.verify(reader,GEN,ident,'0'*64,SIZE,CAP,end))
        reject(lambda:c.verify(reader,GEN,ident|{'prepared_source_sha256':'f'*64},seal,SIZE,CAP,end))
        # Corruption must fail before accepted recovery, with no output retained.
        chunk=store/'00000000.bin'
        raw=chunk.read_bytes()
        chunk.write_bytes(bytes([raw[0]^1])+raw[1:])
        bad=root/'bad.ext4'
        reject(lambda:c.recover(reader,GEN,ident,seal,bad,SIZE,CAP,end))
        assert not bad.exists()
        chunk.write_bytes(raw)
        # Actual high-entropy payload: reserve must fail before first store write.
        random_image=root/'random.ext4'
        with random_image.open('xb') as f:
            for _ in range(SIZE//c.BLOCK): f.write(os.urandom(c.BLOCK))
        rid=ident|{'prepared_source_sha256':hash_image(random_image,SIZE,end)}
        with ScopedMountStore(root/'overflow',GEN,RES) as writer:
            reject(lambda:c.capture(writer,GEN,rid,random_image,SIZE,CAP,RES,end,scratch=root/'scratch'))
        assert not list((root/'overflow').iterdir())
        assert not list((root/'scratch').iterdir())
        # Direct bounded decoder negative cases, including overexpansion.
        header=c.MAGIC+struct.pack('>Q',SIZE)
        for frame in (struct.pack('>I',c.BLOCK+1),
                      struct.pack('>I',4)+b'abcd',
                      struct.pack('>I',len(zlib.compress(b'x'*(c.BLOCK+1))))+zlib.compress(b'x'*(c.BLOCK+1))):
            reject(lambda frame=frame:c.decode_image(io.BytesIO(header+frame),SIZE,original,CAP,end),(ValueError,zlib.error))
        reject(lambda:c.decode_image(io.BytesIO(header),SIZE,original,CAP,end))
        reject(lambda:c.capture(None,GEN,ident,image,SIZE,CAP,RES,end-200,scratch=root/'scratch'),TimeoutError)
        assert hash_image(image,SIZE,end)==original
        print('COMPACT_EXT4_EXACT_ROUNDTRIP_PASS logical_bytes='+str(SIZE)+' encoded_bytes='+str(count)+' persistent_file_bytes='+str(sum(p.stat().st_size for p in store.iterdir())),flush=True)
        print('COMPACT_CAP_CORRUPTION_EXPANSION_IMMUTABILITY_PASS; NO_PROVIDER_ACCESS',flush=True)

if __name__=='__main__': main()
