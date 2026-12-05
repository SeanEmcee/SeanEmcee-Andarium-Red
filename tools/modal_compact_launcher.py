"""Conditional compact preparation launcher.

No provider access on import or review. The production gate in
modal_compact_provider requires independently authenticated owner admission.
Never emit recovery-admission pins from this candidate: final dashboard
capacity evidence and authenticated recovery workflow binding are distinct.
"""
from datetime import datetime,timezone,timedelta
import json
import os
from pathlib import Path
import re
import subprocess
from time import monotonic

from modal_compact_provider import (APPROVAL, GEN, REVIEWED_VOLUME_ID,
    CompactTransaction, reviewed_approval, require_runtime_qualification,
    execute_bound, check_compact_reservation, compute_reserve, verify_consumed_source)
from modal_compact_completion import admit
from modal_compact_credit_budget import (provider_seconds, MAX_PROVIDER_SECONDS,
    PUBLISH_SECONDS, COMMIT_SECONDS, INDEPENDENT_SECONDS, compute_reserve as credit_compute_reserve)
from modal_compact_execution import source_bundle
from modal_compact_runtime import PhaseBudget, VOLUME_MOUNT, single_volume_mount
from modal_changed_layer import remaining
from modal_dependency_ingress import encode
from modal_qualification_admission import ROOT_IMAGE
from modal_existing_input_evidence import SNAPSHOT
from modal_vm_qualification import VOLUME
from modal_prepare_once import verify_idle
from modal_writable_push_route import push_delta,git

REPO='SeanEmcee/SeanEmcee-Andarium-Red'
BRANCH='build/modal-android17-readiness'
WORKFLOW='.github/workflows/andarium-compact-preparation-once.yml'
CONSUMED='97408b572b179e6be3efaa1b28ee823674b46746'
HISTORICAL=('docs/modal-writable-retry-authorization.json',
            'docs/modal-writable-corrected-authorization.json',
            'docs/modal-preparation-owner-evidence.json')
NAME='andarium-compact-preparation-20261204-sixth-once'
PHASES=PhaseBudget(publish_seconds=PUBLISH_SECONDS,commit_seconds=COMMIT_SECONDS,independent_seconds=INDEPENDENT_SECONDS)
PRECHECK_SECONDS=240
MIN_PRODUCER_SECONDS=600
CREATE_MARGIN=30
META_CAP=1024**2


def route(root,env):
    """Exact Git push delta, no absent head_commit.added dependency."""
    root=Path(root).resolve(strict=True)
    sha,parent,changes=push_delta(root,env)
    verify_consumed_source(root,sha)
    if git(root,'diff','--name-only',CONSUMED,sha,'--',*HISTORICAL):
        raise ValueError('consumed preparation evidence changed')
    if any(line.split('\t')[-1] in HISTORICAL for line in changes):
        raise ValueError('consumed preparation evidence touched')
    raw=root/'docs/modal-preparation-next-authorization.json'
    if raw.exists() or raw.is_symlink():
        raise ValueError('competing raw authorization present')
    from modal_sixth_rejected_submission import authorization_path,CORRECTION
    selected=authorization_path(root,sha,parent,changes)
    path=root/selected
    if not path.exists() and not path.is_symlink():
        if any(line.split('\t')[-1] in (APPROVAL,CORRECTION) for line in changes):
            raise ValueError('compact authorization removed or missing')
        return 'review'
    if changes!=('A\t'+selected,):
        raise ValueError('compact launch requires sole new authorization addition')
    doc,plan,source=reviewed_approval(root,env)
    if (source!=sha or doc['reviewed_source']!=parent or
        doc['volume_id']!=REVIEWED_VOLUME_ID or plan.encoded_cap>224*1024**2):
        raise ValueError('compact authorization identity differs')
    return 'prepare'


def github_json(path):
    # Fixed read-only API endpoints, no arbitrary path or query.
    raw=subprocess.check_output(['gh','api','--hostname','github.com','--method','GET',path],
                                timeout=20,stdin=subprocess.DEVNULL)
    if not 0<len(raw)<=META_CAP:
        raise ValueError('dispatch metadata outside bound')
    return json.loads(raw)


def dispatch(root,env,*,fetch=github_json):
    if route(root,env)!='prepare':
        raise ValueError('not an authorized compact preparation push')
    sha=env['GITHUB_SHA']
    runid=env.get('GITHUB_RUN_ID','')
    if not re.fullmatch(r'[1-9][0-9]*',runid):
        raise ValueError('exact first run identity required')
    path='repos/'+REPO
    rows=fetch(path+'/actions/workflows/'+WORKFLOW.rsplit('/',1)[-1]+'/runs?event=push&head_sha='+sha+'&per_page=100')
    if rows.get('total_count')!=1 or not isinstance(rows.get('workflow_runs'),list) or len(rows['workflow_runs'])!=1:
        raise ValueError('single-use preparation workflow history ambiguous')
    row=rows['workflow_runs'][0]
    expected={'id':int(runid),'run_attempt':1,'head_sha':sha,'head_branch':BRANCH,
              'event':'push','path':WORKFLOW,'status':'in_progress'}
    if any(row.get(k)!=v for k,v in expected.items()) or row.get('repository',{}).get('full_name')!=REPO or row.get('head_repository',{}).get('full_name')!=REPO:
        raise ValueError('actual preparation dispatch differs')
    ref=fetch(path+'/git/ref/heads/'+BRANCH)
    if ref.get('ref')!='refs/heads/'+BRANCH or ref.get('object',{}).get('sha')!=sha or ref.get('object',{}).get('type')!='commit':
        raise ValueError('remote preparation branch drift')
    return sha


def workspace_scope(tx,*,idle):
    """Recheck workspace inventory; never claim an account-wide atomic lock.

    Existing owner no-concurrency commitment plus the Actions concurrency
    group are required. The SDK observations detect, not prevent, outside
    account actors. An unexpected resource fails closed.
    """
    tx.workspace.hydrate()
    if tx.workspace.name!='seanemcee':
        raise ValueError('workspace identity drift')
    if [v.name for v in tx.modal.Environment.objects.list()]!=['main']:
        raise ValueError('workspace environment scope changed')
    if [v.name for v in tx.modal.Volume.objects.list(environment_name='main')]!=[VOLUME]:
        raise ValueError('workspace Volume scope changed')
    vol=tx.modal.Volume.from_name(VOLUME,environment_name='main',create_if_missing=False)
    vol.hydrate()
    if vol.object_id!=tx.volume_id or tx.volume_id!=REVIEWED_VOLUME_ID:
        raise ValueError('workspace Volume identity drift')
    active=[v.object_id for v in tx.modal.Sandbox.list()]
    if idle:
        verify_idle()
        if active:
            raise ValueError('unexpected active Sandbox')
    elif not tx.writer_id or active!=[tx.writer_id]:
        raise ValueError('exclusive writer identity lost')


def validate_time(tx):
    # Reserve full original preflight and minimum producer time before any
    # claim, plus bounded publication and independent controller readback.
    prep_end,_=PHASES.cutoff(tx.deadline)
    if remaining(prep_end)<PRECHECK_SECONDS+MIN_PRODUCER_SECONDS+CREATE_MARGIN:
        raise ValueError('insufficient reviewed preparation phase window')
    # Hard provider timeout excludes independent readback; reserve margin
    # for create overhead. Absolute owner deadline is also checked inside
    # guest and controller. Provider API latency is not an absolute timer.
    seconds=min(tx.duration,provider_seconds(remaining(tx.deadline)))
    if not PRECHECK_SECONDS+MIN_PRODUCER_SECONDS+PHASES.publish_seconds<=seconds<=MAX_PROVIDER_SECONDS:
        raise ValueError('provider writer timeout outside reviewed phase budget')
    return seconds


def checked_images(tx):
    root=tx.modal.Image.from_id(ROOT_IMAGE)
    snapshot=tx.modal.Image.from_id(SNAPSHOT)
    if root.object_id!=ROOT_IMAGE or snapshot.object_id!=SNAPSHOT:
        raise ValueError('exact retained image identity differs')
    return root


def checked_sources(tx):
    files=source_bundle(tx.source_root/'tools')
    for name,raw in files.items():
        remaining(tx.deadline)
        if git(tx.source_root,'show',tx.source+':tools/'+name)!=raw:
            raise ValueError('reviewed guest source drift: '+name)
    return len(files)


def reconcile(tx):
    """Provider-authenticated inventory and billing even on failure."""
    try:
        workspace_scope(tx,idle=True)
        if credit_compute_reserve(tx.workspace.billing.rates())!=tx.estimate:
            raise ValueError('authenticated rates changed')
    finally:
        # Existing reconciliation checks zero billed, gross delta, full USD28
        # reserve and idle containers/Sandboxes even if scope check failed.
        tx.reconcile()


def launch(tx,root,env,*,fetch=github_json):
    if type(tx) is not CompactTransaction or tx.state!='reviewed':
        raise ValueError('exact unused compact transaction required')
    tx.verify_activation(fresh=True)
    sb=None;sid=None
    try:
        if dispatch(root,env,fetch=fetch)!=tx.source:
            raise ValueError('controller source differs from first push')
        tx.check_spending()
        workspace_scope(tx,idle=True)
        image=checked_images(tx)
        checked_sources(tx)
        validate_time(tx)
        admit(tx.plan,tx.evidence,tx.deadline,fresh=True)
        tx.claim()
        if tx.state!='claimed':
            raise ValueError('immutable claim not confirmed')
        # No source or approval changes between claim and create.
        if dispatch(root,env,fetch=fetch)!=tx.source:
            raise ValueError('dispatch changed before allocation')
        workspace_scope(tx,idle=True)
        tx.check_spending()
        admit(tx.plan,tx.evidence,tx.deadline,fresh=True)
        mounts=single_volume_mount(tx.volume,expected_id=tx.volume_id)
        if set(mounts)!={VOLUME_MOUNT} or mounts[VOLUME_MOUNT].object_id!=tx.volume_id:
            raise ValueError('exact single provider root not configured')
        tx.verify_activation(fresh=True)
        seconds=validate_time(tx)
        tx.writer_deadline=monotonic()+seconds
        writer_started=datetime.now(timezone.utc)
        tx.writer_started_utc=writer_started.isoformat()
        tx.writer_expires_utc=(writer_started+timedelta(seconds=seconds)).isoformat()
        tx.provider_timeout_seconds=seconds
        # Only one create call. No new app/image/Volume, external network,
        # forwarded secrets, repeated upload, fallback or retry.
        sb=tx.modal.Sandbox.create('sleep','infinity',app=tx.app,image=image,
            name=NAME,cpu=(8,8),memory=(65536,65536),runtime='vm',
            timeout=seconds,block_network=True,volumes=mounts,secrets=[])
        sid=sb.object_id
        if not isinstance(sid,str) or not re.fullmatch(r'sb-[A-Za-z0-9]+',sid):
            raise ValueError('ambiguous newly created writer identity')
        print('COMPACT_PREPARATION_WRITER_ID='+sid,flush=True)
        tx.bind_existing_writer(sid)
        workspace_scope(tx,idle=False)
        # Existing executor owns pinned snapshot mount, exact source staging,
        # original producer, bounded publication, termination and readback.
        pins=execute_bound(tx,PHASES)
        if tx.state!='complete' or tx.terminated() is not True:
            raise ValueError('compact completion or writer termination unverified')
        if not isinstance(pins,dict) or set(pins)!={'source','generation','attempt_sha256','result_sha256'} or pins['source']!=tx.source or pins['generation']!=GEN or any(not isinstance(pins[k],str) or not re.fullmatch(r'[0-9a-f]{64}',pins[k]) for k in ('attempt_sha256','result_sha256')):
            raise ValueError('compact completion pins differ')
    except BaseException:
        tx.state='failed'
        raise
    finally:
        try:
            if sb is not None:
                # Only the exact returned creation handle may be terminated.
                # Never discover/terminate some unrelated active Sandbox.
                if not isinstance(sid,str) or not re.fullmatch(r'sb-[A-Za-z0-9]+',sid) or sb.object_id!=sid:
                    raise ValueError('created writer identity ambiguous; no unrelated termination')
                if sb.poll() is None:
                    sb.terminate(wait=True)
                if type(sb.poll()) is not int:
                    raise ValueError('created writer termination unverified')
        except BaseException:
            tx.state='failed'
            raise
        finally:
            try:reconcile(tx)
            except BaseException:
                tx.state='failed'
                raise
    try:
        tx.check_spending()
        admit(tx.plan,tx.evidence,tx.deadline)
        remaining(tx.deadline)
    except BaseException:
        tx.state='failed'
        raise
    # A successful provider/byte verification is not final dashboard
    # acceptance. Do NOT emit RECOVERY_RECEIPT_PINS or approve compilation.
    scope={'source':tx.source,'generation':GEN,'volume_id':tx.volume_id,
           'writer_id':sid,'capacity':vars(tx.plan),'window':tx.evidence,
           'initial_meter_usd':str(tx.initial),'compute_reserve_usd':str(tx.estimate),
           'credit_budget':tx.credit_budget,'provider_timeout_seconds':tx.provider_timeout_seconds,
           'writer_started_utc':tx.writer_started_utc,'writer_expires_utc':tx.writer_expires_utc,
           'completed_utc':datetime.now(timezone.utc).isoformat()}
    print('COMPACT_PREPARATION_SCOPE='+encode(scope).decode().strip(),flush=True)
    print('COMPACT_PREPARATION_FORENSIC_PINS='+encode(pins).decode().strip(),flush=True)
    print('FINAL_DASHBOARD_CAPACITY_ACCEPTANCE_REQUIRED; NO_RECOVERY_ACTIVATION',flush=True)
    return pins


def main(args):
    root=Path(__file__).resolve().parent.parent
    if args==['--route']:
        result=route(root,os.environ)
        print('COMPACT_PUSH_ROUTE='+result,flush=True)
        with open(os.environ['GITHUB_OUTPUT'],'a',encoding='utf-8') as out:
            out.write('route='+result+'\n')
    elif args==['--activation-review']:
        from modal_compact_activation_review import review
        review(root, require_runtime_qualification)
    elif args==['--admission-check']:
        require_runtime_qualification(root,os.environ)
        print('COMPACT_AUTHENTICATED_OWNER_ADMISSION_PASS; NO_PROVIDER_ACCESS',flush=True)
    elif args==['--once']:
        # CompactTransaction owns the independent full authentication and
        # imports the provider only after it succeeds. No duplicate full
        # historical review in this process, no cached authority.
        # SIGTERM from the outer timeout must enter the same failure cleanup.
        import signal
        def interrupted(signum,frame):
            raise KeyboardInterrupt('compact preparation interrupted')
        signal.signal(signal.SIGTERM,interrupted)
        tx=CompactTransaction(None,root,os.environ)
        launch(tx,root,os.environ)
    else:
        raise SystemExit('explicit reviewed compact command required')

if __name__=='__main__':
    import sys
    main(sys.argv[1:])
