"""New authenticated evidence and bootstrap deadline tests; no provider access."""
import ast
import hashlib
import json
import os
from pathlib import Path
import subprocess
from time import monotonic
from unittest.mock import patch

import modal_authenticated_recovery as auth
import modal_isolated_prepare as iso
from modal_checkpoint_transport import PINS
from modal_dependency_ingress import encode
from modal_offline_kernel import KERNEL_SHA

BASE='7ee72121b1c0af7dfaeadbec854f1a992f2d6a69'
SIZE=8*1024**3
SOURCE='d'*40
GEN='layer-fixture-future'
SEAL='c'*64
IDENT=PINS|{'phase':'source-prepared','prepared_source_sha256':'a'*64,
            'kernel_sha256':KERNEL_SHA,'toolchain_sha256':'b'*64}

def reject(fn,kind=ValueError):
    try: fn()
    except kind: return
    raise AssertionError('invalid evidence accepted')

def evidence_test():
    attempt=encode({'source':SOURCE,'snapshot':PINS['snapshot'],'root':iso.ROOT_IMAGE,
        'timeout':1200,'max_credit_usd':'3','layer_bytes':SIZE,'generation':GEN,
        'compute_ceiling_usd':'1.33603200'})
    result=encode({'generation':GEN,'identity':IDENT,'manifest_sha256':SEAL,
        'verified_bytes':SIZE,'source_restore_verified':False})
    pins={'source':SOURCE,'generation':GEN,'attempt_sha256':hashlib.sha256(attempt).hexdigest(),
          'result_sha256':hashlib.sha256(result).hexdigest()}
    row=b'2026-12-04T05:00:00.1234567Z RECOVERY_RECEIPT_PINS='+encode(pins)
    repo={'full_name':auth.REPO}
    run={'id':123,'head_sha':SOURCE,'path':auth.WORKFLOW,'head_branch':auth.BRANCH,
        'event':'push','run_attempt':1,'status':'completed','conclusion':'success',
        'repository':repo,'head_repository':repo}
    job={'id':456,'name':'prepare','run_id':123,'run_attempt':1,'head_sha':SOURCE,
        'status':'completed','conclusion':'success','steps':[
        {'name':'Single conditional preparation and bounded persistence','conclusion':'success'}]}
    scope='andarium-qualification/'+GEN.removeprefix('layer-')+'/'
    def invoke(*,r=run,j=job,logs=row,remote_result=result,count=1,second=None):
        calls=[]
        read=[]
        def fetch(path,cap,deadline):
            calls.append(path)
            if path==auth.ROOT+'runs/123':
                return encode(second if second is not None and calls.count(path)>1 else r)
            if path==auth.ROOT+'runs/123/jobs?filter=all&per_page=100':
                return encode({'total_count':count,'jobs':[j]})
            assert path==auth.ROOT+'jobs/456/logs'
            return logs
        def receipt(path,cap):
            read.append(path)
            if path==scope+'attempt.json': return attempt
            assert path==scope+'result.json'
            return remote_result
        value=auth.authenticate(123,SOURCE,GEN,IDENT,SEAL,SIZE,receipt,monotonic()+30,fetch=fetch)
        assert read==[scope+'attempt.json',scope+'result.json']
        assert calls==[auth.ROOT+'runs/123',auth.ROOT+'runs/123/jobs?filter=all&per_page=100',
                       auth.ROOT+'jobs/456/logs',auth.ROOT+'runs/123']
        return value
    assert invoke()=={'source':SOURCE,'attempt_sha256':pins['attempt_sha256'],
        'result_sha256':pins['result_sha256'],'attempt':attempt,'result':result}
    for delta in ({'conclusion':'failure'},{'run_attempt':2},{'head_sha':'e'*40},
                  {'path':'other.yml'},{'event':'workflow_dispatch'},{'head_branch':'main'},
                  {'head_repository':{'full_name':'other/repo'}},{'status':'in_progress'}):
        reject(lambda d=delta:invoke(r=run|d))
    for delta in ({'conclusion':'failure'},{'run_attempt':2},{'head_sha':'e'*40},
                  {'name':'regression'},{'run_id':124},{'steps':[]}):
        reject(lambda d=delta:invoke(j=job|d))
    reject(lambda:invoke(count=2))
    reject(lambda:invoke(logs=row+row))
    reject(lambda:invoke(logs=b'echo RECOVERY_RECEIPT_PINS='+encode(pins)))
    reject(lambda:invoke(logs=b'2026-12-04T05:00:00Z RECOVERY_RECEIPT_PINS='+encode(pins|{'generation':'layer-other'})))
    reject(lambda:invoke(remote_result=result+b' '))
    reject(lambda:invoke(second=run|{'run_attempt':2}))
    with patch.object(auth.subprocess,'run') as proc:
        reject(lambda:auth.github_read('repos/other/repo/actions/runs/123',100,monotonic()+30))
        proc.assert_not_called()
    print('AUTHENTICATED_RECOVERY_EVIDENCE_REGRESSION_PASS cases=22; FIXTURE_ACTIONS_RESPONSES_NO_PROVIDER_ACCESS',flush=True)

def producer_deadline():
    # Original inside() starts a fresh duration after host bootstrap. Extract
    # its exact guard assignment to reproduce the reset without running it.
    raw=subprocess.check_output(['git','show',BASE+':tools/modal_isolated_prepare.py'],text=True)
    old=next(n for n in ast.parse(raw).body if isinstance(n,ast.FunctionDef) and n.name=='inside')
    first=next(n for n in old.body if isinstance(n,ast.Assign) and
               any(isinstance(t,ast.Name) and t.id=='guard' for t in n.targets))
    code=compile(ast.Module(body=[first],type_ignores=[]),'previous','exec')
    end=monotonic()+10
    ns=dict(vars(iso),seconds=120,lfs=1)
    exec(code,ns)
    assert ns['guard'].deadline>end+100
    with patch.dict(os.environ,{'ANDARIUM_PHASE_DEADLINE':repr(end)}):
        assert iso.producer_guard(120,1).deadline==end
    with patch.dict(os.environ,{'ANDARIUM_PHASE_DEADLINE':repr(monotonic()-1)}):
        reject(lambda:iso.producer_guard(120,1),TimeoutError)
    for raw in ('nan','inf','invalid'):
        with patch.dict(os.environ,{'ANDARIUM_PHASE_DEADLINE':raw}):
            reject(lambda:iso.producer_guard(120,1))
    with patch.dict(os.environ,{},clear=True):
        reject(lambda:iso.producer_guard(120,1))
    # Verify actual child exec and inside entry are wired to the shared clock.
    src=Path(iso.__file__).read_text()
    tree=ast.parse(src)
    child=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='child_setup')
    inside=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='inside')
    assert 'ANDARIUM_PHASE_DEADLINE' in ast.unparse(child) and 'repr(end)' in ast.unparse(child)
    assert 'producer_guard(seconds, lfs)' in ast.unparse(inside)
    print('ORIGINAL_BOOTSTRAP_DEADLINE_REGRESSION_PASS; NO_HOST_INSTALL',flush=True)

if __name__=='__main__':
    evidence_test()
    producer_deadline()
