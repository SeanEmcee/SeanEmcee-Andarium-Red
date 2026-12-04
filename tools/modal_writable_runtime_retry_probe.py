"""One synthetic compact persistence probe, never a prepared Android source."""
import hashlib
import json
import os
from pathlib import Path
from time import monotonic
from modal_changed_layer import allocate, hash_image, remaining, run, MIB, mount_rows, descriptor_mount_id, real_directory
from modal_checkpoint_transport import PINS, SHA
from modal_compact_topology import CompactCapacity, qualify_views, mount_identity, reject_nested
from modal_compact_guest import setup_views, layout, command
from modal_compact_layer import publish_scoped
from modal_compact_runtime import VOLUME_MOUNT

GEN='layer-compact-dedup-qualification-20261204-routing-fixed-once'
SIZE=64*MIB
CAP=4*MIB
PERSISTENCE_LIMIT=16*MIB
TRANSFER_LIMIT=81*MIB
# Deliberately not the production kernel/toolchain identity. This image
# can never authorize Android recovery, compilation or promotion.
KERNEL=hashlib.sha256(b'andarium synthetic writable qualification only').hexdigest()
TOOLCHAIN=hashlib.sha256(b'andarium synthetic fixture toolchain only').hexdigest()

def plan_for(storage,egress):
    plan=CompactCapacity(CAP,storage,0,egress,0).validate()
    if plan.remote_bytes>PERSISTENCE_LIMIT or plan.transfer_reserve>TRANSFER_LIMIT:
        raise ValueError('qualification reservation exceeds explicit authorization')
    return plan

def fixture_image(root,end):
    image=root/'fixture.ext4'
    allocate(image,SIZE,end)
    payload=root/'payload'
    block=hashlib.shake_256(b'andarium-persistence-qualification-20261204').digest(MIB)
    with payload.open('xb') as f:
        for _ in range(4):
            remaining(end)
            f.write(block)
    run(end,'debugfs','-w','-R','write '+str(payload)+' /qualification-only',str(image))
    run(end,'e2fsck','-fn',str(image))
    ident=PINS|{'phase':'source-prepared','prepared_source_sha256':hash_image(image,SIZE,end),
                'kernel_sha256':KERNEL,'toolchain_sha256':TOOLCHAIN}
    return image,ident

def validate_result(data):
    from modal_checkpoint_transport import identity
    if not isinstance(data,dict) or set(data)!={'generation','identity','manifest_sha256','encoded_bytes','donor_views'} or data['generation']!=GEN:
        raise ValueError('qualification result identity differs')
    ident=data['identity']
    identity(ident)
    if (ident.get('phase')!='source-prepared' or ident['kernel_sha256']!=KERNEL or ident['toolchain_sha256']!=TOOLCHAIN or
        not isinstance(data['manifest_sha256'],str) or not SHA.fullmatch(data['manifest_sha256']) or
        type(data['encoded_bytes']) is not int or not 0<data['encoded_bytes']<=CAP or data['donor_views']!=5):
        raise ValueError('qualification result bounds differ')
    return data

def mount_diagnostic(path,stage):
    """Bounded read-only observation; no paths, backing sources or secrets logged."""
    real_directory(path)
    fd=os.open(path,os.O_PATH|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        rows=mount_rows(path)
        if len(rows)>32:raise ValueError('mount diagnostic row bound exceeded')
        mid=descriptor_mount_id(fd)
        def flags(raw):
            parts=raw.split(b',')
            return {'ro':parts.count(b'ro'),'rw':parts.count(b'rw')}
        data={'stage':stage,'descriptor_id':mid,'descriptor_readonly':bool(os.fstatvfs(fd).f_flag & os.ST_RDONLY),
              'path_readonly':bool(os.statvfs(path).f_flag & os.ST_RDONLY),
              'rows':[{'id':row[0],'mount':flags(row[1]),'super':flags(row[4])} for row in rows]}
        print('WRITABLE_MOUNT_DIAGNOSTIC='+json.dumps(data,sort_keys=True,separators=(',',':')),flush=True)
    finally:os.close(fd)
    return mount_identity(path,readonly=False,provider_root=True)


def main(seconds,storage,egress):
    if type(seconds) is not int or not 0<seconds<=180 or os.geteuid()!=0 or os.uname().machine!='x86_64':
        raise ValueError('exclusive bounded x86_64 guest required')
    end=monotonic()+seconds
    plan=plan_for(storage,egress)
    volume=Path(VOLUME_MOUNT)
    initial_mount=mount_diagnostic(volume,'before_generation')
    reject_nested(volume)
    root=Path('/andarium-writable-qualification-corrected')
    root.mkdir(mode=0o700,exist_ok=False)
    views=root/'views';views.mkdir()
    scratch=root/'scratch';scratch.mkdir()
    writer=root/'writer'
    image,ident=fixture_image(root,end)
    _,_,_,_,inputs=layout(volume,views)
    # Actual production mount setup and scoped commit path, no producer.
    if mount_diagnostic(volume,'before_setup')!=initial_mount:
        raise ValueError('provider mount changed before setup')
    live=setup_views(volume,writer,GEN,inputs,end)
    try:
        aliases=[alias for _,alias in inputs]
        mids=qualify_views(volume,writer,GEN,inputs,aliases+[scratch])
        if mids[0]!=initial_mount or len(mids)!=7:raise ValueError('unexpected actual mount inventory')
        seal,count=publish_scoped(writer,GEN,ident,image,SIZE,CAP,plan.remote_bytes,end,15,
            scratch=scratch,capacity=plan,volume=volume,inputs=inputs,producer_roots=aliases+[scratch])
        if mount_diagnostic(volume,'after_commit')!=initial_mount:
            raise ValueError('provider mount changed after commit')
        data=validate_result({'generation':GEN,'identity':ident,'manifest_sha256':seal,
                              'encoded_bytes':count,'donor_views':len(inputs)})
    finally:
        for target in reversed(live):
            command(end,'umount',str(target))
    remaining(end)
    print('WRITABLE_QUALIFICATION_LOCAL_RESULT='+json.dumps(data,sort_keys=True,separators=(',',':')),flush=True)

if __name__=='__main__':
    import sys
    if len(sys.argv)!=4 or any(not x.isdigit() for x in sys.argv[1:]):
        raise SystemExit('explicit qualification bounds required')
    main(*map(int,sys.argv[1:]))
