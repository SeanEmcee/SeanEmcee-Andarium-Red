"""Independent read-only retrieval of the successful live recovery receipt.

No creation, allocation, upload, deletion, or source mutation.
"""
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from modal_existing_input_evidence import MANIFEST, CAP, pins, read_bounded
from modal_checkpoint_stage import stage_archive
from modal_argmax_recovery_once import PREFIX, PREVIOUS_OPTIMIZED_PREFIX, PREVIOUS_OPTIMIZED_VM, WRITE_CAP
from modal_recovery_once import PREFIX as SECOND_PREFIX
from modal_vm_qualification import ATTEMPT, RESULT, VOLUME, SNAPSHOT
from modal_qualification_reconcile import ROOT_IMAGE, SANDBOX_ID
from modal_recovery_reconcile import RECOVERY_ID, absent

VM1='sb-01M8Z3Z1040VKNQ9NTRDWP0W0F'
VM2='sb-01M8Z43A7P8M1AQHHBDE8Y99BP'


def inspect_live():
    import modal
    from modal.exception import NotFoundError
    w=modal.Workspace.from_context()
    w.hydrate()
    if w.name!='seanemcee':
        raise ValueError('workspace mismatch')
    if [e.name for e in modal.Environment.objects.list()]!=['main']:
        raise ValueError('environment scope changed')
    if [v.name for v in modal.Volume.objects.list(environment_name='main')]!=[VOLUME]:
        raise ValueError('volume scope changed')
    if json.loads(subprocess.check_output(['modal','container','list','--env','main','--json'],text=True,timeout=30))!=[] or list(modal.Sandbox.list()):
        raise ValueError('active resources present')
    vol=modal.Volume.from_name(VOLUME,environment_name='main',create_if_missing=False)
    def marker(path):
        return json.loads(read_bounded(vol,path,4096))
    if marker(ATTEMPT.lstrip('/'))!={'root':ROOT_IMAGE,'source':SNAPSHOT,'timeout':300}:
        raise ValueError('first attempt marker mismatch')
    for prefix,scope,run in (
        (SECOND_PREFIX,'two sequential small fixture VMs; no compilation','47222970516'),
        (PREVIOUS_OPTIMIZED_PREFIX,'optimized two sequential small fixture VMs; no compilation','47227321714'),
        (PREFIX,'ARG_MAX corrected two sequential small fixture VMs; no compilation','47227996290')):
        if marker(prefix+'attempt.json')!={'scope':scope,'root':ROOT_IMAGE,'snapshot':SNAPSHOT,
             'max_vms':2,'timeout_each':300,'max_credit_usd':'1','write_cap':WRITE_CAP,'run':run}:
            raise ValueError('attempt marker mismatch')
    for path in (RESULT.lstrip('/'),SECOND_PREFIX+'fixture.tar',SECOND_PREFIX+'result.json',
                 PREVIOUS_OPTIMIZED_PREFIX+'fixture.tar',PREVIOUS_OPTIMIZED_PREFIX+'result.json'):
        absent(vol,path,NotFoundError)
    print('ALL_FOUR_ATTEMPT_MARKERS_PRESERVED')
    for ident in (SANDBOX_ID,RECOVERY_ID,PREVIOUS_OPTIMIZED_VM,VM1,VM2):
        sb=modal.Sandbox.from_id(ident)
        if sb.object_id!=ident or sb.poll() is None:
            raise ValueError('termination not independently verified')
    print('ALL_FIVE_VMS_TERMINATED; NO_ACTIVE_CONTAINERS')
    receipt=marker(PREFIX+'result.json')
    expected={'vm1':VM1,'vm2':VM2,'base_heads':1239,
              'small_fixture_only':True,'full_resume_verified':False,'compile_admitted':False}
    seal=receipt.get('fixture_sha256')
    if not isinstance(seal,str) or not re.fullmatch(r'[0-9a-f]{64}',seal) or receipt!=dict(expected,fixture_sha256=seal):
        raise ValueError('success receipt mismatch')
    archive=read_bounded(vol,PREFIX+'fixture.tar',131072)
    if hashlib.sha256(archive).hexdigest()!=seal:
        raise ValueError('durable fixture digest mismatch')
    def check(stage):
        p=stage/'andarium-recovery-fixture'
        f=p/'Case'
        if len(f.read_bytes())!=16384 or (p/'case').read_bytes()!=b'lowercase':
            raise ValueError('fixture content mismatch')
        if f.stat().st_mtime_ns!=1700000000123456789 or f.stat().st_mode&0o777!=0o751:
            raise ValueError('fixture metadata mismatch')
        if not os.path.samefile(f,p/'hard') or (p/'sym').readlink()!=Path('Case'):
            raise ValueError('fixture link mismatch')
    with tempfile.TemporaryDirectory() as t:
        f=Path(t)/'fixture.tar'
        f.write_bytes(archive)
        stage_archive(f,t,roots={'andarium-recovery-fixture'},max_bytes=131072,max_entries=20,check=check)
    print('INDEPENDENT_DURABLE_RECOVERY_RECEIPT_AND_ARCHIVE_PASS')
    print('DURABLE_FIXTURE_BYTES='+str(len(archive)))
    print('DURABLE_FIXTURE_SHA256='+seal)
    pins(read_bounded(vol,MANIFEST,CAP))
    if modal.Image.from_id(SNAPSHOT).object_id!=SNAPSHOT:
        raise ValueError('snapshot identity mismatch')
    summary=w.billing.summary(cycle='2026-12')
    m,b=summary.metered_cost,summary.billed_cost
    if any(type(x) is not Decimal or not x.is_finite() for x in (m,b)) or m<0:
        raise ValueError('invalid billing evidence')
    print('CYCLE_METERED_USD='+str(m))
    print('CYCLE_BILLED_USD='+str(b))
    if m>=30 or b>0:
        raise ValueError('spending guard not satisfied')
    print('READ_ONLY_SUCCESS; FULL_ANDROID_PREPARATION_AND_RECOVERY_NOT_ADMITTED')


if __name__=='__main__':
    inspect_live()
