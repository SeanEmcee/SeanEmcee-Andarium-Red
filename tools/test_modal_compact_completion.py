"""New compact completion and original-producer wiring; no provider access."""
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime,timezone
from decimal import Decimal
import hashlib
import io
from pathlib import Path
import struct
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock,patch

import modal_compact_completion as c
import modal_compact_runtime as rt
import modal_compact_layer as layer
import modal_companion_sources as companions
from modal_compact_topology import CompactCapacity,GIB,MIB
from modal_checkpoint_transport import PINS,publish,prefix

GEN='layer-compact-completion-fixture'
SOURCE='d'*40
SIZE=64*MIB
CAP=8*MIB
PLAN=CompactCapacity(CAP,146*GIB,0,0,0)
RATE=Decimal('1.33603200')

def evidence():
    return {'workspace':'seanemcee','observed_utc':datetime.now(timezone.utc).isoformat(),
        'storage_upper_bytes':PLAN.storage_used,'egress_upper_bytes':PLAN.egress_used,
        'storage_allowance_bytes':1024*GIB,'egress_allowance_bytes':1024*GIB,
        'included_compute_usd':30,'monthly_limit_usd':30,'out_of_pocket_limit_usd':0}

def reject(fn,kind=ValueError):
    try:fn()
    except kind:return
    raise AssertionError('unsafe completion accepted')

class Store:
    def __init__(self):self.rows={};self.reads=[]
    def put_once(self,key,raw):
        if key in self.rows:raise FileExistsError(key)
        self.rows[key]=raw
    def read(self,key):
        self.reads.append(key)
        yield self.rows[key]

def completion():
    # This is a logical-byte fixture for the NEW receipt transaction, not
    # a repeated ext4 codec or provider durability qualification.
    zero=b'\0'*MIB
    h=hashlib.sha256()
    for _ in range(64):h.update(zero)
    ident=PINS|{'phase':'source-prepared','prepared_source_sha256':h.hexdigest(),
        'kernel_sha256':c.KERNEL_SHA,'toolchain_sha256':'b'*64}
    raw=layer.MAGIC+struct.pack('>Q',SIZE)+b'\0'*(4*64)
    source=Store()
    seal=publish(source,GEN,ident,io.BytesIO(raw),CAP,PLAN.remote_bytes)
    attempt=c.attempt_receipt(SOURCE,GEN,SIZE,PLAN,1200,RATE)
    def invoke(mode):
        rows={c.control(GEN)+'attempt.json':attempt}
        calls=[]
        external=Store()
        external.rows=source.rows.copy()
        if mode=='corrupt':
            key=prefix(GEN)+'00000000.bin'
            external.rows[key]=external.rows[key]+b'X'
        if mode=='attempt':rows[c.control(GEN)+'attempt.json']=attempt+b' '
        def read(key,cap):
            calls.append('read:'+key.rsplit('/',1)[-1])
            return rows[key]
        def write(key,data,cap):
            calls.append('write:result')
            assert key not in rows
            if mode=='write':raise OSError('fixture publication failure')
            rows[key]=data+b' ' if mode=='result' else data
        def terminated():
            calls.append('terminated')
            return mode!='active'
        def spending():
            calls.append('spending')
            if mode=='spending':raise ValueError('fixture budget exceeded')
        def reconcile():
            calls.append('reconcile')
            if mode=='reconcile':raise OSError('fixture billing unavailable')
        def run():
            return c.complete(source=SOURCE,generation=GEN,ident=ident,seal=seal,
                logical=SIZE,encoded_count=len(raw)+(mode=='count'),plan=PLAN,evidence=evidence(),
                duration=1200,estimate=RATE,deadline=monotonic()+60,store=external,
                read_control=read,write_control=write,terminated=terminated,
                check_spending=spending,reconcile=reconcile)
        if mode=='ok':
            pins=run()
            result=rows[c.control(GEN)+'result.json']
            assert pins=={'source':SOURCE,'generation':GEN,'attempt_sha256':hashlib.sha256(attempt).hexdigest(),
                          'result_sha256':hashlib.sha256(result).hexdigest()}
            assert calls[-2:]==['reconcile','terminated']
            assert calls.index('write:result')>calls.index('spending')
            assert len(external.reads)==2
        else:
            reject(run,(ValueError,OSError))
            assert 'reconcile' in calls
            if mode in ('active','spending','attempt','corrupt','count'):
                assert 'write:result' not in calls
    for mode in ('ok','active','spending','attempt','corrupt','count','write','result','reconcile'):
        invoke(mode)
    reader=c.BoundedReader(source,GEN,1,monotonic()+10)
    reject(lambda:list(reader.read(prefix(GEN)+'manifest.json')))
    reject(lambda:list(reader.read('outside/manifest.json')))
    reject(lambda:c.admit(replace(PLAN,storage_used=145*GIB),evidence(),monotonic()+30))
    print('COMPACT_INDEPENDENT_COMPLETION_RECEIPT_TRANSACTION_PASS; FAILURE_PINS_WITHHELD; NO_PROVIDER_ACCESS',flush=True)

def runtime():
    class Volume:
        object_id='vo-fixture'
        def with_mount_options(self,*,read_only=None,sub_path=None):
            assert read_only is False and sub_path=='/'
            return self
    volume=Volume()
    assert rt.single_volume_mount(volume,expected_id='vo-fixture')=={rt.VOLUME_MOUNT:volume}
    reject(lambda:rt.single_volume_mount(volume,expected_id='vo-other'))
    budget=rt.PhaseBudget(120,30,120)
    end=monotonic()+1200
    prep,pub=budget.cutoff(end)
    assert prep==end-240 and pub==end-120
    reject(lambda:budget.cutoff(monotonic()+700))
    reject(lambda:rt.PhaseBudget(120,120,120).cutoff(end))
    vol=Path('/fixture-volume')
    root_input=Path('/fixture-root-input')
    deps=Path('/fixture-deps');donor=Path('/fixture-donor')
    gitdirs={'producer':Path('/fixture-producer-git'),'Kernarium':Path('/fixture-kernarium-git')}
    inputs=[(vol/rt.ROOT_PREFIX.rstrip('/'),root_input),(vol/rt.DEPS_PREFIX.rstrip('/'),deps),
            (vol/'aosp17',donor)]+[(vol/pin[0],gitdirs[name]) for name,pin in rt.COMPANION_PINS.items()]
    inputs.append(rt.pack_view(vol))
    lower=Path('/fixture-lower');backing=Path('/fixture-backing')
    roots=[a for _,a in inputs]+[lower,backing,rt.CANDIDATE,rt.TOOLS]
    args=dict(volume=vol,writer=Path('/fixture-writer'),generation=GEN,inputs=inputs,producer_roots=roots,
        root_input=root_input,hostroot=Path('/fixture-host'),lower=lower,image=Path('/fixture-image'),
        backing=backing,candidate=rt.CANDIDATE,deps=deps,donor=donor,companion_gitdirs=gitdirs,
        scratch=Path('/fixture-scratch'),plan=PLAN,evidence=evidence(),budget=budget,deadline=end,size=8*GIB,lfs=GIB,git=512*MIB)
    # Dispatch test only: original producer and real provider mount are not run.
    calls=[]
    def prepare(*a,**kw):
        calls.append('prepare')
        assert a[9]==prep and kw=={'companion_gitdirs':gitdirs}
        return {'identity':'fixture'}
    def publish_scoped(*a,**kw):
        calls.append('publish')
        assert a[7]==pub and a[8]==30 and kw['capacity'] is PLAN
        return 'a'*64,100
    with patch.object(rt,'qualify_views',return_value=(1,2,3)),patch.object(rt,'admit'),patch.object(rt,'prepare_detached',side_effect=prepare),patch.object(rt,'publish_scoped',side_effect=publish_scoped):
        for index in range(len(inputs)):
            reject(lambda:rt.prepare_publish(**(args|{'inputs':inputs[:index]+inputs[index+1:]})))
        reject(lambda:rt.prepare_publish(**(args|{'inputs':inputs[:-1]+[(vol/'other',rt.PACK_INPUT)]})))
        assert calls==[]
        reject(lambda:rt.prepare_publish(**(args|{'producer_roots':roots[:-1]})))
        assert calls==[]
        out=rt.prepare_publish(**args)
        assert calls==['prepare','publish'] and out['encoded_bytes']==100
    # Both donor identities must be checked before the first staging write.
    with patch.object(companions,'real_directory',side_effect=lambda p:p),patch.object(companions.os,'statvfs',return_value=SimpleNamespace(f_flag=0)),patch.object(companions,'stage_one') as stage:
        reject(lambda:companions.stage_retained_paths(gitdirs,Path('/fixture-companions'),monotonic()+30))
        stage.assert_not_called()
    print('SINGLE_VOLUME_CONFIGURATION_AND_ORIGINAL_PREP_DISPATCH_PASS; RUNTIME_FIXTURES_ONLY',flush=True)

if __name__=='__main__':
    completion()
    runtime()
