"""Targeted compact acceptance evidence tests; no provider SDK or calls."""
from datetime import datetime,timedelta,timezone
from decimal import Decimal
import copy
import hashlib
import json
from time import monotonic

import modal_compact_acceptance as a
import modal_authenticated_recovery as auth
from modal_compact_completion import make_window,attempt_receipt
from modal_compact_layer import format_for_generation
from modal_checkpoint_transport import PINS
from modal_isolated_prepare import KERNEL_SHA
from modal_dependency_ingress import encode
from test_modal_compact_credit_budget import proof, RATE as CREDIT_RATE, GROSS

SOURCE='d'*40
ACCEPT='e'*40
SEAL='c'*64
SIZE=8*a.GIB
CAP=224*a.MIB
T=datetime(2026,12,4,21,40,tzinfo=timezone.utc)
PLAN=a.CompactCapacity(CAP,146*a.GIB,0,0,0)
IDENT=PINS|{'phase':'source-prepared','prepared_source_sha256':'a'*64,
    'kernel_sha256':KERNEL_SHA,'toolchain_sha256':'b'*64}
RATE=CREDIT_RATE
LEGACY_RATE=Decimal('1.33603200')

def reject(fn):
    try:fn()
    except ValueError:return
    raise AssertionError('unsafe compact acceptance accepted')

def dash(at,storage=146*a.GIB,egress=0):
    return {'workspace':'seanemcee','observed_utc':at.isoformat(),'storage_upper_bytes':storage,
        'egress_upper_bytes':egress,'storage_allowance_bytes':1024*a.GIB,'egress_allowance_bytes':1024*a.GIB,
        'included_compute_usd':30,'monthly_limit_usd':30,'out_of_pocket_limit_usd':0}

def stamp(t):return t.isoformat().replace('+00:00','Z')
def row(t,name,value=None):
    return (stamp(t)+' '+name+('='+encode(value).decode().strip() if isinstance(value,dict) else '='+value if value is not None else '')+'\n').encode()

def step(name,start,end):
    return {'name':name,'status':'completed','conclusion':'success','started_at':stamp(start),'completed_at':stamp(end)}

def run(r,s,path):
    return {'id':r,'head_sha':s,'path':path,'head_branch':a.BRANCH,'event':'push','run_attempt':1,
        'status':'completed','conclusion':'success','repository':{'full_name':a.REPO},'head_repository':{'full_name':a.REPO}}

def job(r,s,j,name,steps):
    return {'id':j,'run_id':r,'head_sha':s,'run_attempt':1,'name':name,'status':'completed','conclusion':'success','steps':steps}

def main():
    window=make_window(dash(T),T+timedelta(seconds=5),T+timedelta(seconds=1505))
    credit=proof(window)
    attempt=attempt_receipt(SOURCE,a.GEN,SIZE,PLAN,1500,RATE,credit_budget=credit)
    result=encode({'generation':a.GEN,'identity':IDENT,'manifest_sha256':SEAL,'verified_bytes':SIZE,
        'source_restore_verified':False,'format':format_for_generation(a.GEN),'encoded_cap':CAP,'encoded_bytes':123456})
    pins={'source':SOURCE,'generation':a.GEN,'attempt_sha256':hashlib.sha256(attempt).hexdigest(),
        'result_sha256':hashlib.sha256(result).hexdigest()}
    scope={'source':SOURCE,'generation':a.GEN,'volume_id':a.REVIEWED_VOLUME_ID,'writer_id':'sb-fixture',
        'capacity':vars(PLAN),'window':window,'credit_budget':credit,
        'provider_timeout_seconds':1200,'writer_started_utc':(T+timedelta(seconds=10)).isoformat(),
        'writer_expires_utc':(T+timedelta(seconds=1210)).isoformat(),
        'initial_meter_usd':str(GROSS),'compute_reserve_usd':str(RATE),'completed_utc':(T+timedelta(seconds=900)).isoformat()}
    finished=T+timedelta(seconds=903)
    observed=T+timedelta(seconds=920)
    final={'schema':1,'preparation_run_id':101,'pins':pins,'volume_id':a.REVIEWED_VOLUME_ID,
        'egress_metric':a.EGRESS_METRIC,'dashboard':dash(observed,146*a.GIB+128*a.MIB,1024),
        'outstanding_storage':0,'outstanding_egress':0,'exclusive_workspace':True}
    now=observed+timedelta(seconds=60)
    ev={'source':SOURCE,'attempt_sha256':pins['attempt_sha256'],'result_sha256':pins['result_sha256'],'attempt':attempt,'result':result}
    acceptance=a.acceptance_pins(101,ACCEPT,ev,scope,PLAN,finished,final,now)
    assert acceptance['dashboard_sha256']==hashlib.sha256(encode(final)).hexdigest()
    for change in ({'exclusive_workspace':False},{'egress_metric':'raw-sdk'},{'pins':pins|{'source':ACCEPT}},
        {'outstanding_storage':-1},{'outstanding_egress':a.GIB},
        {'dashboard':dash(T)},{'dashboard':dash(observed,150*a.GIB,0)},
        {'dashboard':dash(observed,146*a.GIB,a.GIB)},
        {'dashboard':dash(observed,145*a.GIB,0)},
        {'dashboard':dash(observed)|{'out_of_pocket_limit_usd':1}},
        {'dashboard':dash(observed)|{'included_compute_usd':29}},
        {'dashboard':dash(observed)|{'included_compute_usd':42.5,'monthly_limit_usd':42.5}}):
        reject(lambda change=change:a.acceptance_pins(101,ACCEPT,ev,scope,PLAN,finished,final|change,now))
    reject(lambda:a.acceptance_pins(101,ACCEPT,ev,scope,PLAN,finished,final,observed+timedelta(minutes=16)))
    reject(lambda:a.acceptance_pins(101,ACCEPT,ev,scope,PLAN,finished,final,observed-timedelta(seconds=1)))
    print('COMPACT_FINAL_DASHBOARD_ATTESTATION_AND_CONSERVATIVE_CAPS_PASS',flush=True)
    meta=run(101,SOURCE,a.PREPARATION);accmeta=run(102,ACCEPT,a.ACCEPTANCE)
    route=job(101,SOURCE,201,'route',[step('Classify exact compact authorization push',T,T+timedelta(seconds=4))])
    prepare=job(101,SOURCE,202,'prepare',[step('Single compact preparation and bounded independent persistence',T+timedelta(seconds=5),finished)])
    accept=job(102,ACCEPT,203,'accept',[step('Authenticate completed compact checkpoint and final workspace observation',observed,now)])
    prep_log=(row(T+timedelta(seconds=20),'COMPACT_PREPARATION_WRITER_ID','sb-fixture')+
        row(T+timedelta(seconds=900),'COMPACT_PREPARATION_SCOPE',scope)+
        row(T+timedelta(seconds=901),'COMPACT_PREPARATION_FORENSIC_PINS',pins)+
        row(finished,'FINAL_DASHBOARD_CAPACITY_ACCEPTANCE_REQUIRED; NO_RECOVERY_ACTIVATION'))
    base={'runs/101':encode(meta),'runs/101/jobs?filter=all&per_page=100':encode({'total_count':2,'jobs':[route,prepare]}),
        'jobs/201/logs':row(T+timedelta(seconds=1),'COMPACT_PUSH_ROUTE','prepare'),'jobs/202/logs':prep_log,
        'runs/102':encode(accmeta),'runs/102/jobs?filter=all&per_page=100':encode({'total_count':1,'jobs':[accept]}),
        'jobs/203/logs':row(now,'COMPACT_DASHBOARD_ACCEPTANCE_PINS',acceptance)}
    def invoke(changes=None,remote=result,**kwargs):
        data=base|(changes or {})
        def fetch(path,cap,deadline):return data[path.removeprefix(auth.ROOT)]
        def read(path,cap):
            if path==a.control(a.GEN)+'attempt.json':return attempt
            assert path==a.control(a.GEN)+'result.json';return remote
        opts={'acceptance_run':102,'acceptance_source':ACCEPT,'compact_cap':CAP}|kwargs
        return auth.authenticate(101,SOURCE,a.GEN,IDENT,SEAL,SIZE,read,monotonic()+30,fetch=fetch,**opts)
    assert invoke()==ev
    for bad_scope in (scope|{'provider_timeout_seconds':1201},scope|{'writer_expires_utc':(T+timedelta(seconds=1211)).isoformat()},
                      scope|{'credit_budget':credit|{'prior_reserve_usd':'24'}}):
        bad_log=prep_log.replace(encode(scope).strip(),encode(bad_scope).strip())
        reject(lambda:invoke({'jobs/202/logs':bad_log}))
    # Even correctly sealed fixture bytes for a consumed generation cannot
    # pass the lower-level recovery boundary. Preserve successful fourth
    # generation above and assert exact rejection before a read or mount.
    from modal_compact_completion import FAILED_COMPACT_GENERATIONS
    from modal_isolated_prepare import verify_recovery_receipts
    for generation in FAILED_COMPACT_GENERATIONS:
        old_attempt=attempt_receipt(SOURCE,generation,SIZE,PLAN,1500,LEGACY_RATE)
        old_result=encode(json.loads(result)|{'generation':generation})
        old_ev={'source':SOURCE,'attempt_sha256':hashlib.sha256(old_attempt).hexdigest(),
                'result_sha256':hashlib.sha256(old_result).hexdigest(),
                'attempt':old_attempt,'result':old_result}
        try:
            verify_recovery_receipts(generation,IDENT,SEAL,SIZE,old_ev,compact_cap=CAP)
        except ValueError as exc:
            assert str(exc)=='consumed failed compact preparation is ineligible for recovery',str(exc)
        else:raise AssertionError('consumed generation passed recovery receipt gate')
        reject(lambda:auth.authenticate(101,SOURCE,generation,IDENT,SEAL,SIZE,None,monotonic()+30,fetch=None,acceptance_run=102,acceptance_source=ACCEPT,compact_cap=CAP))
    try:
        auth.authenticate(101,SOURCE,'layer-compact-unreviewed',IDENT,SEAL,SIZE,None,monotonic()+30,fetch=None,compact_cap=CAP)
    except ValueError as exc:
        assert str(exc)=='unreviewed compact recovery generation',str(exc)
    else:raise AssertionError('unknown compact generation fell through to legacy recovery')
    print('ALL_FIVE_CONSUMED_COMPACT_GENERATIONS_REJECTED_AT_RECOVERY_BOUNDARY',flush=True)
    for change in ({'run_attempt':2},{'conclusion':'failure'},{'path':auth.WORKFLOW}):
        reject(lambda change=change:invoke({'runs/101':encode(meta|change)}))
        reject(lambda change=change:invoke({'runs/102':encode(accmeta|change)}))
    reject(lambda:invoke({'jobs/201/logs':row(T+timedelta(seconds=1),'COMPACT_PUSH_ROUTE','review')}))
    reject(lambda:invoke({'jobs/202/logs':prep_log+prep_log}))
    reject(lambda:invoke({'jobs/202/logs':prep_log.replace(b'COMPACT_PREPARATION_FORENSIC_PINS=',b'RECOVERY_RECEIPT_PINS=')}))
    reject(lambda:invoke({'jobs/203/logs':base['jobs/203/logs']*2}))
    reject(lambda:invoke({'jobs/203/logs':row(now,'COMPACT_DASHBOARD_ACCEPTANCE_PINS',acceptance|{'preparation_run_id':999})}))
    reject(lambda:invoke({'jobs/203/logs':row(now,'COMPACT_DASHBOARD_ACCEPTANCE_PINS',acceptance|{'dashboard_sha256':'bad'})}))
    reject(lambda:invoke({'jobs/203/logs':row(T,'COMPACT_DASHBOARD_ACCEPTANCE_PINS',acceptance)}))
    reject(lambda:invoke(remote=result+b' '))
    reject(lambda:invoke(acceptance_run=None))
    reject(lambda:invoke(acceptance_source=SOURCE))
    reject(lambda:invoke(compact_cap=CAP-1))
    reject(lambda:a.authenticate_compact(101,SOURCE,'layer-compact-dedup-qualification-20261204-routing-fixed-once',IDENT,SEAL,SIZE,None,monotonic()+30,acceptance_run=102,acceptance_source=ACCEPT,compact_cap=CAP))
    print('COMPACT_AUTHENTICATED_PREPARATION_AND_SEPARATE_ACCEPTANCE_RECOVERY_PASS; NO_PROVIDER_ACCESS',flush=True)

if __name__=='__main__':main()
