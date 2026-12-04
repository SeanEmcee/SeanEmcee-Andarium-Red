"""Compact immutable changed-layer candidate. No launch or provider SDK calls.

Preserve every logical image byte (including filesystem metadata and free
space), not merely visible files. Bound encoded bytes before publication;
incompressible inputs fail closed. A caller must independently qualify the
provider scope, billing classification, aggregate storage and transfer caps.
"""
import hashlib
from collections import deque
import io
import os
from pathlib import Path
import struct
import tempfile
import zlib

from modal_changed_layer import (size_ok, image_check, allocated_image, hash_image,
                                 remaining, run, real_directory, nonoverlap, mounted)
from modal_checkpoint_transport import identity, publish, verified_chunks, ScopedMountStore, MANIFEST_CAP, CHUNK, prefix
from modal_checkpoint_transaction import DeadlineStore, ChunkReader

BLOCK=1024**2
MAGIC=b'ANDLAYER-C1\x00'
DEDUP_MAGIC=b'ANDLAYER-C2\x00'
WINDOW=64


def format_for_generation(generation):
    prefix(generation)
    return 'ANDLAYER-C2' if generation.startswith('layer-compact-dedup-') else 'ANDLAYER-C1'


def magic_for(codec):
    if codec=='ANDLAYER-C1':return MAGIC
    if codec=='ANDLAYER-C2':return DEDUP_MAGIC
    raise ValueError('unknown compact format')


ZERO=b'\0'*BLOCK


def validate(generation,ident,size,cap):
    identity(ident)
    size_ok(size)
    if not generation.startswith('layer-compact-') or ident.get('phase')!='source-prepared':
        raise ValueError('distinct compact source generation required')
    if type(cap) is not int or not len(MAGIC)+8<cap<size:
        raise ValueError('explicit smaller encoded payload bound required')


def encode_image(image,size,expected,sink,cap,deadline,*,codec='ANDLAYER-C1'):
    image_check(image,size)
    total=0
    digest=hashlib.sha256()
    def emit(data):
        nonlocal total
        remaining(deadline)
        if len(data)>cap-total:
            raise ValueError('compact image exceeds reserved payload')
        if sink.write(data)!=len(data):
            raise OSError('short compact image write')
        total+=len(data)
    emit(magic_for(codec)+struct.pack('>Q',size))
    history=deque(maxlen=WINDOW)
    with image.open('rb') as f:
        before=os.fstat(f.fileno())
        for _ in range(size//BLOCK):
            remaining(deadline)
            raw=f.read(BLOCK)
            if len(raw)!=BLOCK:
                raise ValueError('short source image')
            digest.update(raw)
            fingerprint=hashlib.sha256(raw).digest() if codec=='ANDLAYER-C2' else None
            distance=0
            if fingerprint is not None and raw!=ZERO:
                # Exact equality, not just a hash match. Bounded history;
                # no cross-generation references or external donor reads.
                for i,(prior_hash,prior) in enumerate(reversed(history),1):
                    if fingerprint==prior_hash and raw==prior:
                        distance=i
                        break
            if distance:
                emit(struct.pack('>I',BLOCK+distance))
            else:
                encoded=b'' if raw==ZERO else zlib.compress(raw,6)
                if len(encoded)>=BLOCK:
                    encoded=raw
                emit(struct.pack('>I',len(encoded)))
                emit(encoded)
            if fingerprint is not None:
                history.append((fingerprint,raw))
        after=os.fstat(f.fileno())
        if f.read(1) or (before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_size,after.st_mtime_ns,after.st_ctime_ns):
            raise ValueError('source image changed during encoding')
    if digest.hexdigest()!=expected:
        raise ValueError('logical image seal mismatch')
    remaining(deadline)
    return total


def decode_image(source,size,expected,cap,deadline,sink=None,*,codec='ANDLAYER-C1'):
    total=0
    digest=hashlib.sha256()
    def take(n):
        nonlocal total
        remaining(deadline)
        if n>cap-total:
            raise ValueError('encoded stream exceeds reservation')
        data=source.read(n)
        if len(data)!=n:
            raise ValueError('truncated compact stream')
        total+=n
        return data
    magic=magic_for(codec)
    history=deque(maxlen=WINDOW)
    if take(len(magic))!=magic or struct.unpack('>Q',take(8))[0]!=size:
        raise ValueError('compact header mismatch')
    for _ in range(size//BLOCK):
        length=struct.unpack('>I',take(4))[0]
        if length>BLOCK:
            distance=length-BLOCK
            if codec!='ANDLAYER-C2' or not 1<=distance<=len(history):
                raise ValueError('invalid compact back-reference')
            raw=history[-distance]
        elif length==0:
            raw=ZERO
        elif length==BLOCK:
            raw=take(length)
        else:
            obj=zlib.decompressobj()
            raw=obj.decompress(take(length),BLOCK+1)
            if len(raw)!=BLOCK or not obj.eof or obj.unused_data or obj.unconsumed_tail:
                raise ValueError('invalid bounded compressed frame')
        if codec=='ANDLAYER-C2':history.append(raw)
        digest.update(raw)
        if sink is not None and sink.write(raw)!=BLOCK:
            raise OSError('short reconstructed image write')
    # Exhaust transport: verified_chunks checks whole encoded digest at EOF.
    if source.read(1) or digest.hexdigest()!=expected:
        raise ValueError('compact trailing data or logical seal mismatch')
    remaining(deadline)
    return total


def capture(store,generation,ident,image,size,cap,reserved,deadline,*,scratch):
    validate(generation,ident,size,cap)
    minimum=cap+MANIFEST_CAP+4096*((cap+CHUNK-1)//CHUNK+2)
    if type(reserved) is not int or reserved<minimum:
        raise ValueError('compact metadata reservation inadequate')
    real_directory(scratch)
    nonoverlap(scratch,image)
    fs=os.statvfs(scratch)
    if fs.f_bavail*fs.f_frsize<cap:
        raise ValueError('compact local scratch capacity missing')
    # Complete bounded encoding and seal verification before any store write.
    with tempfile.TemporaryFile(dir=scratch) as encoded:
        count=encode_image(image,size,ident['prepared_source_sha256'],encoded,cap,deadline,
                           codec=format_for_generation(generation))
        encoded.flush()
        encoded.seek(0)
        seal=publish(DeadlineStore(store,deadline),generation,ident,encoded,cap,reserved)
        if hash_image(image,size,deadline)!=ident['prepared_source_sha256']:
            raise ValueError('original image changed during compact publication')
    return seal,count


def verify(store,generation,ident,seal,size,cap,deadline,*,sink=None):
    validate(generation,ident,size,cap)
    chunks=verified_chunks(DeadlineStore(store,deadline),generation,ident,seal,cap)
    with io.BufferedReader(ChunkReader(chunks)) as reader:
        return decode_image(reader,size,ident['prepared_source_sha256'],cap,deadline,sink,
                            codec=format_for_generation(generation))


def recover(store,generation,ident,seal,image,size,cap,deadline,*,expected_count=None):
    validate(generation,ident,size,cap)
    if expected_count is not None and (type(expected_count) is not int or not 0<expected_count<=cap):
        raise ValueError('invalid pinned compact count')
    real_directory(image.parent)
    fd=os.open(image,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    try:
        with os.fdopen(fd,'wb') as output:
            os.posix_fallocate(output.fileno(),0,size)
            remaining(deadline)
            count=verify(store,generation,ident,seal,size,cap,deadline,sink=output)
            if expected_count is not None and count!=expected_count:
                raise ValueError('authenticated compact count differs')
            output.flush()
            os.fsync(output.fileno())
        allocated_image(image,size)
        if hash_image(image,size,deadline)!=ident['prepared_source_sha256']:
            raise ValueError('restored compact image seal mismatch')
        run(deadline,'e2fsck','-fn',str(image))
        remaining(deadline)
        return count
    except BaseException:
        image.unlink()
        raise


def publish_scoped(mount,generation,ident,image,size,cap,reserved,deadline,commit_seconds,*,scratch,capacity,volume,inputs,producer_roots):
    """Internal mount candidate; no provider allocation or remote SDK export.

    Exclusive scoped mount must be proven inaccessible to the producer.
    The caller must establish actual provider quota and transfer semantics.
    The returned seal is NOT independent remote verification.
    """
    from modal_compact_topology import CompactCapacity, qualify_views
    if type(capacity) is not CompactCapacity or capacity.encoded_cap!=cap:
        raise ValueError('explicit compact aggregate reservation required')
    capacity.validate()
    if type(reserved) is not int or reserved!=capacity.remote_bytes:
        raise ValueError('compact reserved bytes differ from admitted plan')
    view=qualify_views(volume,mount,generation,inputs,producer_roots)
    real_directory(mount)
    nonoverlap(volume,mount,image,scratch)
    if not mounted(mount) or os.statvfs(mount).f_flag & os.ST_RDONLY:
        raise ValueError('exclusive writable scoped mount required')
    if type(commit_seconds) is not int or not 0<commit_seconds<remaining(deadline):
        raise ValueError('invalid compact commit reserve')
    if run(deadline,'losetup','-j',str(image)).strip():
        raise ValueError('compact image still attached')
    run(deadline,'e2fsck','-fn',str(image))
    with ScopedMountStore(mount,generation,reserved) as writer:
        seal,count=capture(writer,generation,ident,image,size,cap,reserved,
                           deadline-commit_seconds,scratch=scratch)
    # The writer is now populated, so check the original kernel mount ID
    # instead of repeating the empty-generation admission.
    from modal_compact_topology import mount_identity
    def check_commit_scope():
        if (mount_identity(volume,readonly=False,provider_root=True)!=view[0] or
            mount_identity(mount,readonly=False)!=view[1] or
            not os.path.samefile(volume/prefix(generation).rstrip('/'),mount)):
            raise ValueError('compact provider root or writer scope changed')
    check_commit_scope()
    # Modal documents sync on the provider-mounted path, not a local bind
    # alias. The sole writer has already closed all checkpoint files.
    run(deadline,'sync',str(volume))
    check_commit_scope()
    remaining(deadline)
    return seal,count
