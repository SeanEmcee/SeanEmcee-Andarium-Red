"""Compact authenticated recovery dispatch and real local confined mount views."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
from time import monotonic
from types import SimpleNamespace as NS
from contextlib import ExitStack
from unittest.mock import patch, Mock

import modal_compact_layer as compact
import modal_compact_topology as topology
import modal_isolated_prepare as iso
import modal_authenticated_recovery as auth
from modal_changed_layer import allocate, hash_image, mounted
from modal_checkpoint_transport import PINS, prefix
from modal_dependency_ingress import encode

G=topology.GIB
M=topology.MIB
SIZE=64*M
CAP=8*M
GEN='layer-compact-integration-fixture'
SOURCE='d'*40

def reject(fn,kind=ValueError):
    try: fn()
    except kind: return
    raise AssertionError('unsafe operation accepted')

def capacity():
    p=topology.CompactCapacity(CAP,146*G,0,0,0)
    assert p.validate() is p
    assert p.transfer_reserve==4*p.remote_bytes+32*M
    from dataclasses import replace
    for changes in ({'storage_used':150*G-p.storage_reserve},
                    {'egress_used':G-p.transfer_reserve},
                    {'outstanding_storage':2*G},
                    {'outstanding_egress':G},
                    {'encoded_cap':G},{'storage_used':True}):
        reject(lambda c=changes:replace(p,**c).validate())
    assert replace(p,storage_used=150*G-p.storage_reserve-1,
                   egress_used=G-p.transfer_reserve-1).validate()
    print('COMPACT_AGGREGATE_CAPACITY_BOUNDARIES_PASS no_exemption_assumed',flush=True)
    return p

def evidence(ident,seal,count):
    attempt={'source':SOURCE,'snapshot':PINS['snapshot'],'root':iso.ROOT_IMAGE,
        'timeout':1200,'max_credit_usd':'3','layer_bytes':SIZE,'generation':GEN,
        'compute_ceiling_usd':'1.33603200','format':'ANDLAYER-C1','encoded_cap':CAP}
    result={'generation':GEN,'identity':ident,'manifest_sha256':seal,'verified_bytes':SIZE,
            'source_restore_verified':False,'format':'ANDLAYER-C1','encoded_cap':CAP,'encoded_bytes':count}
    def pack(a,b):
        x,y=encode(a),encode(b)
        return {'source':SOURCE,'attempt':x,'result':y,
                'attempt_sha256':hashlib.sha256(x).hexdigest(),'result_sha256':hashlib.sha256(y).hexdigest()}
    good=pack(attempt,result)
    assert iso.verify_recovery_receipts(GEN,ident,seal,SIZE,good,compact_cap=CAP)
    reject(lambda:iso.verify_recovery_receipts(GEN,ident,seal,SIZE,good))
    for a,b in ((attempt|{'encoded_cap':CAP-1},result),
                (attempt,result|{'format':'raw'}),
                (attempt,result|{'encoded_bytes':CAP+1}),
                (attempt,result|{'encoded_bytes':True}),
                (attempt,result|{'verified_bytes':count})):
        reject(lambda a=a,b=b:iso.verify_recovery_receipts(GEN,ident,seal,SIZE,pack(a,b),compact_cap=CAP))
    # Use the existing Actions evidence path with a new compact receipt.
    repo={'full_name':auth.REPO}
    run={'id':123,'head_sha':SOURCE,'path':auth.WORKFLOW,'head_branch':auth.BRANCH,
        'event':'push','run_attempt':1,'status':'completed','conclusion':'success',
        'repository':repo,'head_repository':repo}
    job={'id':456,'name':'prepare','run_id':123,'run_attempt':1,'head_sha':SOURCE,
        'status':'completed','conclusion':'success','steps':[
        {'name':'Single conditional preparation and bounded persistence','conclusion':'success'}]}
    pins={k:good[k] for k in ('source','attempt_sha256','result_sha256')}|{'generation':GEN}
    def fetch(path,cap,end):
        if path==auth.ROOT+'runs/123':return encode(run)
        if path==auth.ROOT+'runs/123/jobs?filter=all&per_page=100':return encode({'total_count':1,'jobs':[job]})
        assert path==auth.ROOT+'jobs/456/logs'
        return b'2026-12-04T05:00:00Z RECOVERY_RECEIPT_PINS='+encode(pins)
    def receipt(path,cap):
        assert path.startswith('andarium-qualification/'+GEN.removeprefix('layer-')+'/')
        return good[path.rsplit('/',1)[1].removesuffix('.json')]
    assert auth.authenticate(123,SOURCE,GEN,ident,seal,SIZE,receipt,monotonic()+30,fetch=fetch,compact_cap=CAP)==good
    return good,pack(attempt,result|{'encoded_bytes':count+1})

def topology_and_recovery(plan):
    with tempfile.TemporaryDirectory(prefix='andarium-topology-') as t:
        root=Path(t).resolve()
        names=('volume','writer','alias','rogue','reader','scratch','producer',
               'root-input','host','lower','backing','candidate','deps','donor')
        for n in names:(root/n).mkdir()
        volume,writer,alias,rogue,reader,scratch,producer=(root/n for n in names[:7])
        paths=[root/n for n in names[7:]]
        root_input,host,lower,backing,candidate,deps,donor=paths
        def command(*args):
            subprocess.run(args,check=True,timeout=15,stdout=subprocess.DEVNULL)
        def bind(src,dst,ro=False):
            command('mount','--bind',str(src),str(dst))
            if ro:command('mount','-o','remount,bind,ro',str(dst))
        try:
            command('mount','-t','tmpfs','-o','size=128m','tmpfs',str(volume))
            origin=volume/prefix(GEN).rstrip('/')
            origin.mkdir(parents=True)
            source=volume/'retained'
            source.mkdir()
            (source/'input').write_bytes(b'immutable original')
            bind(origin,writer)
            bind(source,alias,True)
            bind(origin,rogue)
            views=[(source,alias)]
            roots=[alias,producer]
            assert len(topology.qualify_views(volume,writer,GEN,views,roots))==3
            reject(lambda:topology.qualify_views(volume,writer,GEN,views,roots+[rogue]))
            command('mount','-o','remount,bind,rw',str(alias))
            reject(lambda:topology.qualify_views(volume,writer,GEN,views,roots))
            command('mount','-o','remount,bind,ro',str(alias))
            reject(lambda:topology.qualify_views(volume,rogue,GEN,[(source,alias)],roots+[writer]))
            image=root/'image.ext4'
            end=monotonic()+100
            allocate(image,SIZE,end)
            ident=PINS|{'phase':'source-prepared','prepared_source_sha256':hash_image(image,SIZE,end),
                        'kernel_sha256':iso.KERNEL_SHA,'toolchain_sha256':'b'*64}
            seal,count=compact.publish_scoped(writer,GEN,ident,image,SIZE,CAP,plan.remote_bytes,end,10,
                scratch=scratch,capacity=plan,volume=volume,inputs=views,producer_roots=roots)
            reject(lambda:topology.qualify_views(volume,writer,GEN,views,roots))
            command('umount',str(rogue))
            command('umount',str(writer))
            bind(origin,reader,True)
            store=topology.ScopedReadStore(reader,GEN)
            reject(lambda:list(store.read(prefix('layer-compact-other')+'manifest.json')))
            good,bad_count=evidence(ident,seal,count)
            # Real reconstruction and count verification at the existing
            # restore controller boundary; original producer and mounts
            # beyond that point are simulated, not acceptance evidence.
            limits=NS(payload=CAP,expanded=SIZE,restore_seconds=120,validate=lambda:None)
            restored=root/'restored.ext4'
            args=(store,GEN,ident,seal,root_input,host,lower,restored,backing,candidate,deps,donor,limits,60,1,0)
            class Attached(Exception):pass
            with ExitStack() as stack:
                for k,v in {'CANDIDATE':candidate,'verify_immutable_inputs':Mock(),
                    'inspect_mount':lambda p:iso.BASELINE,'mounted':lambda p:True,
                    'attach':Mock(side_effect=Attached)}.items():
                    stack.enter_context(patch.object(iso,k,v))
                # Override only the non-provider disk/reserve check; actual
                # scoped store and compact restore still perform real I/O.
                original_statvfs=os.statvfs
                def fs(p):
                    if p==lower:return NS(f_flag=os.ST_RDONLY)
                    if p==restored.parent:return NS(f_bavail=100*G,f_frsize=1)
                    return original_statvfs(p)
                stack.enter_context(patch.object(iso.os,'statvfs',side_effect=fs))
                reject(lambda:iso.restore_controller(*args,receipt_evidence=good))
                assert not restored.exists()
                reject(lambda:iso.restore_controller(*args,receipt_evidence=bad_count,compact_capacity=plan))
                assert not restored.exists()
                iso.attach.assert_not_called()
                reject(lambda:iso.restore_controller(*args,receipt_evidence=good,compact_capacity=plan),Attached)
                iso.attach.assert_called_once()
                assert iso.attach.call_args.args[4]==SIZE
            assert hash_image(restored,SIZE,end)==ident['prepared_source_sha256']
            assert (source/'input').read_bytes()==b'immutable original'
            print('COMPACT_LOCAL_SCOPED_MOUNT_PUBLICATION_AND_READONLY_READER_PASS',flush=True)
            print('COMPACT_AUTHENTICATED_RECEIPT_AND_ORIGINAL_RECOVERY_DISPATCH_PASS; ORIGINAL_PRODUCER_NOT_RUN',flush=True)
        finally:
            for p in (reader,rogue,writer,alias,volume):
                if mounted(p): command('umount',str(p))

if __name__=='__main__':topology_and_recovery(capacity())
