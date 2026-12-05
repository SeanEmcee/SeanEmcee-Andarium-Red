"""Source-only compact launcher prerequisite review. No Modal access or activation."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
from time import monotonic

from modal_authenticated_recovery import github_read, ROOT, META_CAP, LOG_CAP

BASE='f3336c6c001615f62c862757cf5199ab757bed66'
REPO='SeanEmcee/SeanEmcee-Andarium-Red'
BRANCH='build/modal-android17-readiness'
LAUNCHER='tools/modal_compact_launcher.py'
ADDITION="    elif args==['--activation-review']:\n        from modal_compact_activation_review import review\n        review(root, require_runtime_qualification)\n"
ANCHOR="    elif args==['--once']:\n"
CHANGES={LAUNCHER,'tools/modal_compact_activation_review.py',
         'tools/test_modal_compact_activation_review.py',
         '.github/workflows/andarium-compact-activation-review.yml',
         '.github/workflows/andarium-compact-launcher-review.yml',
         'docs/MODAL_ANDROID17_READINESS_HANDOFF.md'}
ABSENT=('docs/modal-compact-next-authorization.json',
        'docs/modal-preparation-next-authorization.json',
        'docs/modal-compact-final-dashboard.json')
LOCK='compact launcher and final workspace admission integration unverified'
# Historical source-only tests are distinct from actual provider receipts.
REVIEWS=(
    (47428681900,145375877976,'42bbd5a035dba70d75c00fc808efdc47b8f308cf',
     'andarium-compact-window-review.yml',
     'Verify immutable window, transfer reservations and actual guest request protocol',
     ('COMPACT_IMMUTABLE_ADMISSION_WINDOW_AND_UNCHANGED_CAPS_PASS',
      'PREPARATION_CURRENT_RUNTIME_BINDINGS_PASS; PRODUCTION_LAUNCH_LOCK_PRESERVED',
      'COMPACT_GUEST_ENTRY_EFFECTIVE_PROVIDER_ROOT_PASS; NO_MOUNTS_OR_PROVIDER_ACCESS',
      'EXACT_COMPACT_GUEST_SOURCE_REQUEST_RESULT_AND_DEADLINE_PASS; RUNTIME_LOCK_PRESERVED',
      'COMPACT_ADAPTER_SCOPE_SHARED_CAP_AND_SINGLE_USE_STATE_PASS; RUNTIME_LOCK_PRESERVED')),
    (47429578123,145379030157,'ea39b7a1b97853bc7b09013f53d38191b2dcf7c0',
     'andarium-compact-launcher-review.yml',
     'Preserve accepted source and test dormant single-use launcher',
     ('COMPACT_ACTUAL_PUSH_AND_LOCAL_SINGLE_USE_DISPATCH_PASS; NO_PROVIDER_ACCESS',
      'COMPACT_SINGLE_CREATE_CONFIG_PHASES_FAILURE_CLEANUP_AND_FINAL_RECONCILIATION_PASS; PRODUCTION_LOCK_PRESERVED')),
    (47430606958,145382585953,'da8f4091f3ed2038374ab447a757cb7f9aeabe31',
     'andarium-compact-acceptance-review.yml',
     'Test final dashboard and recovery evidence without provider access',
     ('COMPACT_FINAL_DASHBOARD_ATTESTATION_AND_CONSERVATIVE_CAPS_PASS',
      'COMPACT_AUTHENTICATED_PREPARATION_AND_SEPARATE_ACCEPTANCE_RECOVERY_PASS; NO_PROVIDER_ACCESS')),
    (47430986176,145383891399,BASE,'andarium-compact-acceptance-review.yml',
     'Test final dashboard and recovery evidence without provider access',
     ('COMPACT_READONLY_ACCEPTANCE_ADAPTER_AND_FAILURE_GATES_PASS; NO_PROVIDER_ACCESS',)),
)

def git(root,*args):
    return subprocess.check_output(['git','-C',str(root),*args],timeout=15,
                                   stdin=subprocess.DEVNULL)

def verify_source(root):
    root=Path(root).resolve(strict=True)
    # A review may only add its own files and a precisely scoped launcher
    # command. All other production sources, workflows, tests, historical
    # approvals and inputs remain byte-for-byte at the accepted baseline.
    git(root,'merge-base','--is-ancestor',BASE,'HEAD')
    changed=set(git(root,'diff','--name-only',BASE,'HEAD').decode().splitlines())
    if changed!=CHANGES or git(root,'status','--porcelain','--untracked-files=all'):
        raise ValueError('activation review checkout differs from reviewed delta')
    original=git(root,'show',BASE+':'+LAUNCHER).decode()
    if original.count(ANCHOR)!=1 or (root/LAUNCHER).read_text()!=original.replace(ANCHOR,ADDITION+ANCHOR):
        raise ValueError('launcher production path changed')
    legacy='.github/workflows/andarium-compact-launcher-review.yml'
    original_review=git(root,'show',BASE+':'+legacy).decode()
    corrected=original_review.replace(' tools/modal_authenticated_recovery.py ',' ').replace(
        '          test ! -e docs/modal-compact-next-authorization.json',
        '          git diff --exit-code da8f4091f3ed2038374ab447a757cb7f9aeabe31 HEAD -- tools/modal_authenticated_recovery.py\n'
        '          test ! -e docs/modal-compact-next-authorization.json')
    if (root/legacy).read_text()!=corrected:
        raise ValueError('unreviewed historical launcher guard change')
    if any((root/name).exists() or (root/name).is_symlink() for name in ABSENT):
        raise ValueError('production authorization or attestation present')

def stamp(value):
    if not isinstance(value,str) or not value.endswith('Z'):
        raise ValueError('missing UTC evidence timestamp')
    return datetime.fromisoformat(value[:-1]+'+00:00')

def authenticate_review(spec,deadline,*,fetch=github_read,branch=BRANCH):
    if branch not in (BRANCH,'review/modal-free-credit-feasibility-20261204','review/modal-runtime-scale-20261204','review/modal-promotion-compatibility-20261204'):
        raise ValueError('unreviewed source review branch')
    rid,jid,source,workflow,step_name,markers=spec
    def get(path,cap):
        raw=fetch(ROOT+path,cap,deadline)
        if not isinstance(raw,bytes) or not 0<len(raw)<=cap:
            raise ValueError('review evidence outside bound')
        return raw
    def metadata():
        data=json.loads(get('runs/'+str(rid),META_CAP))
        expected={'id':rid,'head_sha':source,'head_branch':branch,'event':'push',
                  'run_attempt':1,'status':'completed','conclusion':'success',
                  'path':'.github/workflows/'+workflow}
        if any(data.get(k)!=v for k,v in expected.items()) or any(
                data.get(k,{}).get('full_name')!=REPO for k in ('repository','head_repository')):
            raise ValueError('exact first successful review run required')
        return data
    first=metadata()
    jobs=json.loads(get('runs/'+str(rid)+'/jobs?filter=all&per_page=100',META_CAP))
    if jobs.get('total_count')!=1 or not isinstance(jobs.get('jobs'),list) or len(jobs['jobs'])!=1:
        raise ValueError('review job history ambiguous')
    job=jobs['jobs'][0]
    expected={'id':jid,'run_id':rid,'head_sha':source,'run_attempt':1,
              'name':'review','status':'completed','conclusion':'success'}
    if any(job.get(k)!=v for k,v in expected.items()):
        raise ValueError('exact first successful review job required')
    steps=[s for s in job.get('steps',[]) if s.get('name')==step_name or s.get('number')==3]
    if len(steps)!=1 or any(steps[0].get(k)!=v for k,v in
            {'name':step_name,'number':3,'status':'completed','conclusion':'success'}.items()):
        raise ValueError('review executable step not authenticated')
    start,end=(stamp(steps[0][k]) for k in ('started_at','completed_at'))
    if not start<=end<=start+timedelta(minutes=3):
        raise ValueError('review step interval invalid')
    found=[]; times=[]
    prefixes=tuple(m.split(';',1)[0] for m in markers)
    for line in get('jobs/'+str(jid)+'/logs',LOG_CAP).decode('utf-8-sig').splitlines():
        ts,sep,body=line.partition(' ')
        if sep and any(body.startswith(p) for p in prefixes):
            t=stamp(ts)
            if not start<=t<end+timedelta(seconds=1):
                raise ValueError('review marker outside executable step')
            found.append(body);times.append(t)
    if tuple(found)!=markers or times!=sorted(set(times)):
        raise ValueError('review markers missing, altered, duplicate or unordered')
    if metadata()!=first:
        raise ValueError('review run metadata drift')
    return rid

def review(root,lock,*,fetch=github_read):
    verify_source(root)
    try:
        lock()
    except ValueError as e:
        if str(e)!=LOCK:
            raise
    else:
        raise ValueError('production lock unexpectedly opened')
    deadline=monotonic()+100
    for spec in REVIEWS:
        authenticate_review(spec,deadline,fetch=fetch)
    print('COMPACT_EXACT_ACTIVATION_PREREQUISITES_REVIEWED; PRODUCTION_LOCK_PRESERVED; NO_PROVIDER_ACCESS',flush=True)
