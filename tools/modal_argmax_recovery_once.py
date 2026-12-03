"""Separately authorized optimized recovery attempt, maximum two sequential VMs.

No compile, network, new images, mounted volumes or original source writes.
All provider execution is guarded by the reviewed first-attempt workflow.
"""
from datetime import datetime, timezone, timedelta
from decimal import Decimal
import importlib.metadata
import inspect
import io
import json
import os
import subprocess
import sys
from time import monotonic

from modal_existing_input_evidence import MANIFEST, CAP, pins, read_bounded
from modal_qualification_admission import ROOT_IMAGE, owner_scope, rates_per_second, check_event, OWNER_EVIDENCE_UNTIL
from modal_qualification_budget import compute_ceiling
from modal_vm_qualification import SNAPSHOT, VOLUME, ATTEMPT, RESULT, inspect_provider, config
from modal_qualification_reconcile import SANDBOX_ID
from modal_recovery_reconcile import RECOVERY_ID, absent
from modal_recovery_once import PREFIX as OLD_PREFIX
from modal_checkpoint_transport import put_verified, digest
from modal_recovery_protocol import FIXTURE_CAP, encode_payload, decode_payload, execute_existing

PREFIX = 'andarium-recovery-tests/20261203-argmax-corrected-once/'
PREVIOUS_OPTIMIZED_PREFIX = 'andarium-recovery-tests/20261203-optimized-once/'
PREVIOUS_OPTIMIZED_VM = 'sb-01M8Z3PGX4M4XBW0XMPD9VVVA2'
WRITE_CAP = 256 * 1024
CREDIT_CAP = Decimal('1')
PRIOR_RESERVE = Decimal('3')


def budget(summary, rates, initial=None):
    metered,billed=summary.metered_cost,summary.billed_cost
    if any(type(v) is not Decimal or not v.is_finite() for v in (metered,billed)):
        raise ValueError('invalid billing evidence')
    if metered<0 or billed>0 or metered+PRIOR_RESERVE+CREDIT_CAP>Decimal('30'):
        raise ValueError('insufficient monthly included allowance or net charge')
    cpu,ram=rates_per_second(rates)
    ceiling=2*compute_ceiling(cpu,ram)
    if ceiling>CREDIT_CAP/2:
        raise ValueError('compute ceiling exceeds half-credit reserve')
    if initial is not None:
        if metered<initial or metered-initial+ceiling>CREDIT_CAP:
            raise ValueError('metered delta leaves inadequate full compute reserve')
    return metered,ceiling


class Store:
    def __init__(self,volume):
        self.volume,self.written=volume,0
    def put_once(self,path,data):
        if (path not in {PREFIX+n for n in ('attempt.json','fixture.tar','result.json')}
            or not isinstance(data,bytes) or not 0<len(data)<=FIXTURE_CAP
            or self.written+len(data)>WRITE_CAP):
            raise ValueError('write outside new bounded fixture reservation')
        self.written+=len(data)
        with self.volume.batch_upload(force=False) as batch:
            batch.put_file(io.BytesIO(data),'/'+path)
    def read(self,path):
        if path not in {PREFIX+n for n in ('attempt.json','fixture.tar','result.json')}:
            raise ValueError('read outside new fixture prefix')
        return self.volume.read_file(path)


def guards(modal, initial=None, *, final=False):
    from modal.exception import NotFoundError
    now=datetime.now(timezone.utc)
    # Never extend historical owner evidence. For allocation retain the
    # original 15-minute margin; final read-only reconciliation can run later.
    if not final and now+timedelta(minutes=15)>=OWNER_EVIDENCE_UNTIL:
        raise ValueError('reviewed dashboard evidence expires too soon')
    w=modal.Workspace.from_context()
    w.hydrate()
    containers=json.loads(subprocess.check_output(
        ['modal','container','list','--env','main','--json'],text=True,timeout=30))
    owner_scope(now,w.name,containers)
    app=inspect_provider(modal)
    metered,ceiling=budget(w.billing.summary(cycle='2026-12'),w.billing.rates(),initial)
    print('ARGMAX_METERED_USD='+str(metered),flush=True)
    print('ARGMAX_TWO_VM_COMPUTE_CEILING_USD='+str(ceiling),flush=True)
    print('ARGMAX_PRIOR_THREE_AUTHORIZATIONS_RESERVED; NET_BILLED_NONPOSITIVE',flush=True)
    vol=modal.Volume.from_name(VOLUME,environment_name='main',create_if_missing=False)
    first=json.loads(read_bounded(vol,ATTEMPT.lstrip('/'),4096))
    second=json.loads(read_bounded(vol,OLD_PREFIX+'attempt.json',4096))
    if first!={'root':ROOT_IMAGE,'source':SNAPSHOT,'timeout':300}:
        raise ValueError('original marker mismatch')
    if second!={'scope':'two sequential small fixture VMs; no compilation',
                'root':ROOT_IMAGE,'snapshot':SNAPSHOT,'max_vms':2,
                'timeout_each':300,'max_credit_usd':'1','write_cap':262144,
                'run':'47222970516'}:
        raise ValueError('previous recovery marker mismatch')
    third=json.loads(read_bounded(vol,PREVIOUS_OPTIMIZED_PREFIX+'attempt.json',4096))
    if third!={'scope':'optimized two sequential small fixture VMs; no compilation',
               'root':ROOT_IMAGE,'snapshot':SNAPSHOT,'max_vms':2,
               'timeout_each':300,'max_credit_usd':'1','write_cap':262144,
               'run':'47227321714'}:
        raise ValueError('prior optimized marker mismatch')
    for path in (RESULT.lstrip('/'),OLD_PREFIX+'fixture.tar',OLD_PREFIX+'result.json',
                 PREVIOUS_OPTIMIZED_PREFIX+'fixture.tar',PREVIOUS_OPTIMIZED_PREFIX+'result.json'):
        absent(vol,path,NotFoundError)
    for ident in (SANDBOX_ID,RECOVERY_ID,PREVIOUS_OPTIMIZED_VM):
        s=modal.Sandbox.from_id(ident)
        if s.object_id!=ident or s.poll() is None:
            raise ValueError('prior termination not corroborated')
    manifest=read_bounded(vol,MANIFEST,CAP)
    pins(manifest)
    if decode_payload(encode_payload(manifest,CAP),CAP)!=manifest:
        raise ValueError('manifest transport mismatch')
    root,snapshot=modal.Image.from_id(ROOT_IMAGE),modal.Image.from_id(SNAPSHOT)
    if root.object_id!=ROOT_IMAGE or snapshot.object_id!=SNAPSHOT:
        raise ValueError('image identity mismatch')
    # Storage bounds rely on owner dashboard evidence within the previously
    # reviewed window: one 145.1 GiB volume, 1 TiB-month allowance, 0 egress
    # usage, $0 spend limit, $30 included credits. Authenticated inventory
    # is current; hard-limit/byte-level dashboard data is not exposed here.
    # Only 256 KiB new bytes and bounded public manifest/fixture transfers.
    print('ARGMAX_SCOPE_MARKERS_MANIFEST_PASS; MAX_NEW_BYTES='+str(WRITE_CAP),flush=True)
    return app,vol,root,snapshot,manifest,metered


def run_vm(modal,app,root,snapshot,number,raw,*,file_hash=None):
    if number not in (1,2):
        raise ValueError('invalid VM number')
    sb=None
    try:
        sb=modal.Sandbox.create('sleep','infinity',app=app,image=root,
            name='andarium-argmax-corrected-20261203-vm'+str(number),**config())
        print('ARGMAX_VM'+str(number)+'_ID='+sb.object_id,flush=True)
        if number==1:
            sb.mount_image('/work/aosp17',snapshot)
            print('ARGMAX_VM1_SNAPSHOT_MOUNT_RETURNED',flush=True)
        value=execute_existing(sb,number,raw,file_hash=file_hash)
        return sb.object_id,value
    finally:
        if sb is not None:
            sb.terminate(wait=True)
            if sb.poll() is None:
                raise RuntimeError('termination unverified')
            print('ARGMAX_VM'+str(number)+'_TERMINATION_VERIFIED',flush=True)


def launch():
    import modal
    from modal.exception import NotFoundError
    check_event(os.environ)
    if importlib.metadata.version('modal')!='1.6.4':
        raise ValueError('unreviewed SDK')
    if 'timeout' not in inspect.signature(modal.Sandbox.exec).parameters:
        raise ValueError('guest timeout unavailable')
    app,vol,root,snapshot,manifest,initial=guards(modal)
    for name in ('attempt.json','fixture.tar','result.json'):
        absent(vol,PREFIX+name,NotFoundError)
    store=Store(vol)
    marker=json.dumps({'scope':'ARG_MAX corrected two sequential small fixture VMs; no compilation',
        'root':ROOT_IMAGE,'snapshot':SNAPSHOT,'max_vms':2,'timeout_each':300,
        'max_credit_usd':'1','write_cap':WRITE_CAP,'run':os.environ['GITHUB_RUN_ID']},
        sort_keys=True).encode()
    put_verified(store,PREFIX+'attempt.json',marker)
    print('ARGMAX_NEW_ATTEMPT_CONSUMED',flush=True)
    first,value=run_vm(modal,app,root,snapshot,1,manifest)
    archive,seal,file_hash=value
    print('ARGMAX_VM1_ALL_1239_BASE_HEADS_PASS',flush=True)
    t=monotonic()
    put_verified(store,PREFIX+'fixture.tar',archive)
    print('ARGMAX_FIXTURE_PUBLISH_READBACK_SECONDS='+str(round(monotonic()-t,3)),flush=True)
    del archive,value,manifest
    app,vol,root,snapshot,_,_=guards(modal,initial)
    if read_bounded(vol,PREFIX+'attempt.json',4096)!=marker:
        raise ValueError('new attempt record changed')
    t=monotonic()
    restored=read_bounded(vol,PREFIX+'fixture.tar',FIXTURE_CAP)
    if digest(restored)!=seal:
        raise ValueError('independent persistent readback mismatch')
    print('ARGMAX_FIXTURE_RESTORE_READ_SECONDS='+str(round(monotonic()-t,3)),flush=True)
    second,value=run_vm(modal,app,root,snapshot,2,restored,file_hash=file_hash)
    if second==first or value is not None:
        raise ValueError('independent VM verification failed')
    print('ARGMAX_VM2_FIXTURE_CONTENT_AND_METADATA_PASS',flush=True)
    guards(modal,initial,final=True)
    receipt=json.dumps({'vm1':first,'vm2':second,'base_heads':1239,
        'fixture_sha256':seal,'small_fixture_only':True,
        'full_resume_verified':False,'compile_admitted':False},sort_keys=True).encode()
    put_verified(store,PREFIX+'result.json',receipt)
    print('ARGMAX_TWO_VM_SMALL_FIXTURE_PASS; FULL_ANDROID_RECOVERY_UNVERIFIED; NO_COMPILE_ADMISSION',flush=True)


def selftest():
    from types import SimpleNamespace as N
    d=Decimal
    rates={'cpu_hour_cost_sandbox':d('0.141912'),'mem_gib_hour_cost_sandbox':d('0.024012')}
    def summary(m,b='0'):
        return N(metered_cost=d(m),billed_cost=d(b))
    assert budget(summary('1.44507752'),rates)==(d('1.44507752'),d('0.44534400'))
    assert budget(summary('1.55'),rates,d('1.44507752'))[0]==d('1.55')
    for s,initial in ((summary('26.01'),None),(summary('1','0.01'),None),
                      (summary('NaN'),None),(summary('2.1'),d('1.44507752')),
                      (summary('1.4'),d('1.44507752'))):
        try: budget(s,rates,initial)
        except ValueError: pass
        else: raise AssertionError('unsafe budget admitted')
    assert config()['timeout']==300 and config()['block_network'] and config()['volumes']=={}
    class Sandbox:
        object_id='fixture'
        terminated=False
        def mount_image(self,*args): pass
        def terminate(self,wait): self.terminated=wait
        def poll(self): return 0 if self.terminated else None
    class Provider:
        count=0
        @classmethod
        def create(cls,*args,**kwargs):
            cls.count+=1
            return Sandbox()
    from unittest.mock import patch
    module=sys.modules[__name__]
    with patch.object(module,'execute_existing',side_effect=ValueError('fixture failure')):
        try: run_vm(N(Sandbox=Provider),None,None,None,1,b'fixture')
        except ValueError: pass
        else: raise AssertionError('guest failure swallowed')
    assert Provider.count==1
    print('PASS: corrected budget with three prior reserves, cumulative delta and fail-stop guest lifecycle; local only')


if __name__=='__main__':
    if sys.argv[1:]==['--selftest']:
        selftest()
    elif sys.argv[1:]==['--run']:
        launch()
    else:
        raise SystemExit('unsupported command')
