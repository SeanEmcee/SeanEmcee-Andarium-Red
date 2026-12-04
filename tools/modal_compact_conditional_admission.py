"""Credential-free, fail-closed production admission. No provider operations."""
from datetime import datetime, timezone, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
from time import monotonic
from types import SimpleNamespace

from modal_compact_activation_review import authenticate_review, github_read, git
from modal_compact_completion import EGRESS_METRIC, check_dashboard, make_window, admit
from modal_compact_provider import APPROVAL, reviewed_approval, verify_consumed_source
from modal_prepare_once import authorized_duration
from modal_writable_push_route import push_delta

BASE='ee67b5c89048eec2336b6a4be4bc7e68be23999d'
OWNER='SeanEmcee'
DECISION='docs/modal-compact-third-activation-decision.json'
WORKFLOW='andarium-compact-conditional-admission-review.yml'
STEP='Test conditional admission and authenticate prior review evidence'
MARKERS=('COMPACT_CONDITIONAL_ADMISSION_GATES_PASS; NO_PROVIDER_ACCESS',
         'COMPACT_PRIOR_ACTIVATION_REVIEWS_AUTHENTICATED; PRODUCTION_LOCK_PRESERVED')
PRIOR=(
    (47432982673,145390802930,BASE,'andarium-compact-activation-review.yml',
     'Test exact activation evidence and authenticate reviewed launcher prerequisites',
     ('COMPACT_ACTIVATION_REVIEW_EXACT_RUN_JOB_STEP_AND_FAILURE_GATES_PASS; NO_PROVIDER_ACCESS',
      'COMPACT_EXACT_ACTIVATION_PREREQUISITES_REVIEWED; PRODUCTION_LOCK_PRESERVED; NO_PROVIDER_ACCESS')),
    (47432981385,145390800249,BASE,'andarium-compact-launcher-review.yml',
     'Preserve accepted source and test dormant single-use launcher',
     ('COMPACT_ACTUAL_PUSH_AND_LOCAL_SINGLE_USE_DISPATCH_PASS; NO_PROVIDER_ACCESS',
      'COMPACT_SINGLE_CREATE_CONFIG_PHASES_FAILURE_CLEANUP_AND_FINAL_RECONCILIATION_PASS; PRODUCTION_LOCK_PRESERVED')),
)
ACCEPTED_CANDIDATE='83e2ba42dba273630e6eb5626dabe6e522944d51'
PRIOR=(*PRIOR,
    (47433824713,145393774923,ACCEPTED_CANDIDATE,WORKFLOW,STEP,MARKERS),
    (47433824533,145393774796,ACCEPTED_CANDIDATE,'andarium-compact-launcher-review.yml',
     'Preserve accepted source and test dormant single-use launcher',
     ('COMPACT_ACTUAL_PUSH_AND_LOCAL_SINGLE_USE_DISPATCH_PASS; NO_PROVIDER_ACCESS',
      'COMPACT_SINGLE_CREATE_CONFIG_PHASES_FAILURE_CLEANUP_AND_FINAL_RECONCILIATION_PASS; PRODUCTION_LOCK_PRESERVED')),
)
INTEGRATION_BASE='d150ccd715f4fc84ee91cd8b2c56cca00a0d8636'
PRIOR=(*PRIOR,(47435019949,145397854965,INTEGRATION_BASE,WORKFLOW,STEP,MARKERS))
RETRY_BASE='bbd0baa3dfe7922800d7f5a8c8bf0a6b3f088377'
PRIOR=(*PRIOR,
    (47435816811,145400556185,'cba27625ba0cfbac041c336ccae53f37fe05486c',WORKFLOW,STEP,MARKERS),
    (47439518886,145413250022,RETRY_BASE,'andarium-compact-retained-repo-review.yml',
     'Verify exact retained Repo pin in preparation and recovery',
     ('RETAINED_REPO_EXACT_PRODUCTION_PIN_AND_REJECTION_PASS; NO_PROVIDER_ACCESS',)),
)
# These two successful jobs use different named steps from the source-review
# job. Authenticate their exact step receipts with the existing RunEvidence.
EXTRA=(
    (47439002945,145411479535,'6361bf47e0f2e14303195f67fc162f3a62c90af6',
     '.github/workflows/andarium-offline-repo-lfs.yml','control',
     (('Actual fresh local Repo control initialization under network isolation',
       ('ACTUAL_REPO_RETAINED_REVISION_AND_TREE_REJECTION_PASS; NO_PRODUCTION_PIN_CHANGE',)),
      ('Deliver actual missing objects from read-only donor inside network isolation',
       ('ACTUAL_PINNED_REPO_LOCAL_ONLY_SYNC_PASS path=external/chromium-webview/patches revision=ef69054c74f7d8306446969136c806738169f1e1',
        'ACTUAL_READ_ONLY_DONOR_GIT_DELIVERY_AND_OFFLINE_CHECKOUT_PASS',)))),
    (47438606716,145410142634,'799bf09ba8b31f9dd5c47bb39a51e82f9e73002f',
     '.github/workflows/andarium-source-prep-admission-evidence.yml','evidence',
     (('Read authenticated billing breakdown and exact SDK capabilities',
       ('FAILED_PREPARATION_TERMINATED=sb-01M91JG2G3JEJ19EA63KX1JDVD STATUS=137',
        'CONSUMED_PREPARATION_ATTEMPT_SHA256=60b3e59528f019269f5b869c2700731ddefcb9b939b2e088374d22ce81b65e33',
        'FAILED_PREPARATION_RESULT_ABSENT','FAILED_PREPARATION_MANIFEST_ABSENT',
        'FAILED_COMPACT_READ_ONLY_DIAGNOSIS_COMPLETE; NO_ALLOCATION_OR_PROVIDER_WRITES')),)),
)
REVIEWED_RETRY='9b326a76ea12a9baa38b5f7bd6fb3a50751904d9'
PRIOR=(*PRIOR,(47440340672,145416126307,REVIEWED_RETRY,WORKFLOW,STEP,MARKERS))
THIRD_BASE='9387c72cfbd5e78488e5f84ac5ded6d23334c99b'
PRIOR=(*PRIOR,
    (47443692603,145427628299,'be1a7b0577c7b8372fc6880e5d54ca8994c6a115',WORKFLOW,STEP,MARKERS),
    (47444948098,145431899060,'b279b7cc55e5a90cea04b70fba7c45b740b80686',
     'andarium-offline-host-manifest-review.yml',
     'Reproduce actual missing fd alias and verify confined manifest stream',
     ('ACTUAL_CHROOT_NO_DEV_FD_MANIFEST_REPRODUCTION_AND_FIX_PASS; NO_PROVIDER_ACCESS',)),
)
EXTRA=(*EXTRA,
    (47445377424,145433369284,THIRD_BASE,
     '.github/workflows/andarium-source-prep-admission-evidence.yml','evidence',
     (('Read authenticated billing breakdown and exact SDK capabilities',
       ('ORIGINAL_FAILED_COMPACT_RECEIPT_AND_TERMINATION_REVERIFIED',
        'FAILED_RETRY_RESULT_ABSENT','FAILED_RETRY_MANIFEST_ABSENT',
        'FAILED_RETRY_TERMINATED=sb-01M91N47TMDDPF12HEHXAZ0N9W STATUS=137',
        'CONSUMED_RETRY_ATTEMPT_SHA256=52fcec8b1e2afa18f44cba4586d3e2711f8506cce5a0a90896808787641060fe',
        'THIRD_ATTEMPT_CONSERVATIVE_EXPOSURE_USD=21.05932453 COMPUTE_RESERVE_USD=1.33603200',
        'BOTH_FAILED_COMPACT_ATTEMPTS_AUTHENTICATED; NO_ALLOCATION_OR_PROVIDER_WRITES')),)),
)
DELTA={'M\ttools/modal_compact_completion.py',
       'M\ttools/modal_compact_provider.py',
       'M\ttools/modal_compact_execution.py',
       'M\ttools/modal_compact_launcher.py',
       'M\ttools/modal_compact_acceptance.py',
       'M\ttools/modal_authenticated_recovery.py',
       'M\t.github/workflows/andarium-compact-preparation-once.yml',
       'M\t.github/workflows/andarium-compact-acceptance.yml',
       'M\ttools/modal_compact_conditional_admission.py',
       'M\ttools/test_modal_compact_provider.py',
       'M\ttools/test_modal_compact_conditional_admission.py',
       'M\ttools/test_modal_compact_acceptance_adapter.py',
       'M\t.github/workflows/andarium-compact-launcher-review.yml',
       'M\t.github/workflows/andarium-compact-provider.yml',
       'M\t.github/workflows/andarium-compact-acceptance-review.yml',
       'M\t.github/workflows/andarium-readonly-runtime-evidence.yml',
       'M\tdocs/MODAL_ANDROID17_READINESS_HANDOFF.md'}

def authenticate_retry_evidence(deadline,fetch):
    from modal_compact_acceptance import RunEvidence
    for rid,jid,source,wf,name,steps in EXTRA:
        run=RunEvidence(rid,source,wf,{name},deadline,fetch)
        if run.jobs[name]['id']!=jid:
            raise ValueError('retry prerequisite job identity differs')
        for step,markers in steps:
            prefixes=tuple(m.split('=',1)[0] for m in markers)
            # RunEvidence compares receipt keys before the first "=". The
            # actual sync receipt includes "=" in its path field.
            rows,_=run.markers(name,step,prefixes,181)
            if tuple(rows)!=markers:
                raise ValueError('retry prerequisite receipt differs')
        run.meta()

def sha(value):
    return isinstance(value,str) and re.fullmatch(r'[0-9a-f]{40}',value) is not None

def candidate(root,source):
    # Production source must be the exact independently reviewed integration.
    if not sha(source) or git(root,'rev-list','--parents','-n','1',source).decode().split()!=[source,THIRD_BASE]:
        raise ValueError('activation candidate is not the exact reviewed successor')
    verify_consumed_source(root,source)
    changes=git(root,'diff-tree','--no-commit-id','--name-status','--no-renames','-r',source).decode().splitlines()
    if set(changes)!=DELTA or len(changes)!=len(DELTA):
        raise ValueError('activation candidate contains unrelated changes')

def strict_json(raw):
    # JSON's default last-key-wins behavior is unsuitable for an immutable
    # decision or capacity reservation. Reject ambiguity at every depth.
    def pairs(items):
        out={}
        for key,value in items:
            if key in out:
                raise ValueError('duplicate key in owner record: '+key)
            out[key]=value
        return out
    def nonfinite(value):
        raise ValueError('nonfinite value in owner record: '+value)
    return json.loads(raw,object_pairs_hook=pairs,parse_constant=nonfinite)

def clean(root):
    if git(root,'status','--porcelain','--untracked-files=all'):
        raise ValueError('conditional admission checkout is not clean')
    for name in ('docs/modal-preparation-next-authorization.json','docs/modal-compact-final-dashboard.json','docs/modal-compact-retry-final-dashboard.json','docs/modal-compact-third-final-dashboard.json'):
        path=root/name
        if path.exists() or path.is_symlink():
            raise ValueError('competing authorization or premature acceptance')

def decision(root,parent):
    path=root/DECISION
    if path.is_symlink() or not path.is_file() or path.resolve(strict=True)!=path or not 0<path.stat().st_size<=4096:
        raise ValueError('separate owner activation decision required')
    raw=path.read_bytes()
    d=strict_json(raw)
    keys={'schema','reviewed_candidate','review_run_id','review_job_id','production_activation_approved',
          'exclusive_workspace','egress_metric'}
    if not isinstance(d,dict) or set(d)!=keys or type(d['schema']) is not int or d['schema']!=1 or \
       d['production_activation_approved'] is not True or d['exclusive_workspace'] is not True or \
       d['egress_metric']!=EGRESS_METRIC or not sha(d['reviewed_candidate']) or \
       any(type(d[k]) is not int or d[k]<=0 for k in ('review_run_id','review_job_id')):
        raise ValueError('explicit reviewed owner activation and exclusive workspace required')
    source=d['reviewed_candidate']
    candidate(root,source)
    if git(root,'rev-list','--parents','-n','1',parent).decode().split()!=[parent,source] or \
       git(root,'diff-tree','--no-commit-id','--name-status','--no-renames','-r',parent).decode().splitlines()!=['A\t'+DECISION] or \
       git(root,'show',parent+':'+DECISION)!=raw:
        raise ValueError('activation decision must be sole addition to independently reviewed candidate')
    return d,raw

def identity(root,env,*,fetch=None):
    """Read exact immutable owner records and authenticated current dispatch."""
    from modal_compact_launcher import dispatch,github_json
    root=Path(root).resolve(strict=True)
    clean(root)
    current,parent,changes=push_delta(root,env)
    if changes!=('A\t'+APPROVAL,):
        raise ValueError('sole preparation authorization addition required')
    if env.get('GITHUB_ACTOR')!=OWNER or env.get('GITHUB_TRIGGERING_ACTOR')!=OWNER:
        raise ValueError('owner-account first push required')
    event=strict_json(Path(env['GITHUB_EVENT_PATH']).read_bytes())
    if event.get('sender',{}).get('login')!=OWNER:
        raise ValueError('owner-account push sender required')
    d,raw=decision(root,parent)
    doc,plan,source=reviewed_approval(root,env)
    approval=git(root,'show',current+':'+APPROVAL)
    if strict_json(approval)!=doc:
        raise ValueError('owner authorization decoding differs')
    if source!=current or doc['reviewed_source']!=parent:
        raise ValueError('authorization not bound to activation decision')
    remote=github_json if fetch is None else fetch
    def owner_fetch(path):
        data=remote(path)
        if '/actions/workflows/' in path:
            rows=data.get('workflow_runs')
            if not isinstance(rows,list) or len(rows)!=1 or any(
                    rows[0].get(k,{}).get('login')!=OWNER for k in ('actor','triggering_actor')):
                raise ValueError('authenticated preparation owner-account run required')
        return data
    if dispatch(root,env,fetch=owner_fetch)!=current:
        raise ValueError('preparation dispatch differs')
    proof={'authorization_sha':current,'decision_sha':parent,
           'candidate_sha':d['reviewed_candidate'],
           'authorization_sha256':hashlib.sha256(approval).hexdigest(),
           'decision_sha256':hashlib.sha256(raw).hexdigest(),
           'run_id':env['GITHUB_RUN_ID']}
    return proof,d,doc,plan

def fresh_window(doc,plan):
    from modal_compact_launcher import validate_time
    start=monotonic()
    now=datetime.now(timezone.utc)
    dash=doc['dashboard']
    check_dashboard(dash)
    duration=authorized_duration(dash,now)
    window=make_window(dash,now,now+timedelta(seconds=duration))
    admit(plan,window,start+duration,fresh=True)
    validate_time(SimpleNamespace(deadline=start+duration,duration=duration))

def conditional_admission(root,env,*,fetch=None,fetch_evidence=github_read):
    """Authenticate before SDK import. No claim, provider calls or recovery pins.

    Owner-account identity is not proof of human consent. Never manufacture
    a decision or authorization based on passing source tests.
    """
    proof,d,doc,plan=identity(root,env,fetch=fetch)
    deadline=monotonic()+100
    for spec in PRIOR:
        authenticate_review(spec,deadline,fetch=fetch_evidence)
    authenticate_retry_evidence(deadline,fetch_evidence)
    spec=(d['review_run_id'],d['review_job_id'],d['reviewed_candidate'],WORKFLOW,STEP,MARKERS)
    authenticate_review(spec,deadline,fetch=fetch_evidence)
    if identity(root,env,fetch=fetch)!=(proof,d,doc,plan):
        raise ValueError('conditional admission evidence changed during review')
    fresh_window(doc,plan)
    return proof

def recheck_admission(root,env,proof,*,fresh,fetch=None):
    """Rebind the controller's already-authenticated identity; no renewal.

    Only the transaction uses this after its full authentication. The
    immutable transaction clock still owns expiry, including after create.
    """
    actual,_,doc,plan=identity(root,env,fetch=fetch)
    if actual!=proof:
        raise ValueError('authenticated activation identity changed')
    if fresh:
        fresh_window(doc,plan)
    return actual

def historical(root):
    candidate(root,git(root,'rev-parse','HEAD').decode().strip())
    clean(root)
    for name in (DECISION,APPROVAL):
        p=root/name
        if p.exists() or p.is_symlink():
            raise ValueError('source-only review cannot contain activation or preparation authorization')
    from modal_compact_provider import require_runtime_qualification
    from modal_compact_activation_review import LOCK
    try:
        require_runtime_qualification()
    except ValueError as e:
        if str(e)!=LOCK:raise
    else:raise ValueError('unconditional access unexpectedly allowed')
    try:
        require_runtime_qualification(root,os.environ)
    except ValueError:pass
    else:raise ValueError('production access without owner records')
    deadline=monotonic()+100
    for spec in PRIOR:
        authenticate_review(spec,deadline)
    authenticate_retry_evidence(deadline,github_read)
    print(MARKERS[1],flush=True)

if __name__=='__main__':
    import sys
    if sys.argv[1:]!=['--historical']:raise SystemExit('explicit historical review required')
    historical(Path(__file__).resolve().parent.parent)
