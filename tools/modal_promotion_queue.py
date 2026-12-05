"""Queue-only successor of the exact promoted source. No Modal operations.

Four original cancellations remain cancellations. Independently authenticate
the eight live guards, the original isolated review, and four new isolated
queue jobs. No rerun, no owner consent, no recovery eligibility.
"""
import json
from datetime import timedelta
from time import monotonic
from modal_promotion_guard import (RUNTIME,BRANCH,REPO,DIR,ABSENT,SHA,JOBS,git,
    validate_candidate as original_candidate,review_spec as original_spec,
    REVIEW_BRANCH as ORIGINAL_BRANCH)
from modal_compact_activation_review import authenticate_review,github_read
from modal_compact_acceptance import RunEvidence,timestamp
from modal_changed_layer import remaining

PROMOTED='5bf7c56c49e2838ff7a1e244e1d4e5197974e21a'
QUEUE_BRANCH='review/modal-promotion-queue-20261204'
WORKFLOW='andarium-promotion-queue-review.yml'
STEP='Qualify queue successor and authenticate preserved promotion evidence'
PROBE_STEP='Verify exact cancelled review path without provider access'
PROBE_MARKER='QUEUE_CANCELLED_PATH_ISOLATED_PASS'
MARKERS=('QUEUE_EXACT_SUCCESSOR_AND_ALL_TRIGGER_PATHS_PASS; NO_PROVIDER_ACCESS',
         'QUEUE_PREVIOUS_PROMOTION_REVIEW_AND_EIGHT_LIVE_RECEIPTS_AUTHENTICATED; FOUR_CANCELLATIONS_PRESERVED',
         'COMPACT_CONDITIONAL_ADMISSION_GATES_PASS; NO_PROVIDER_ACCESS',
         'RUNTIME_EXACT_GUEST_SOURCE_BINDING_PASS; NO_PROVIDER_ACCESS')
PROBES={"orchestration":"andarium-compact-orchestration.yml","execution":"andarium-compact-execution.yml","provider":"andarium-compact-provider.yml","exposure":"andarium-compact-exposure.yml"}
QUEUE_FILES=["andarium-compact-orchestration.yml","andarium-compact-execution.yml","andarium-compact-provider.yml","andarium-compact-exposure.yml","andarium-compact-admission-review.yml","andarium-compact-snapshot.yml"]
DELTA={tuple(x) for x in [["M",".github/workflows/andarium-compact-orchestration.yml"],["M",".github/workflows/andarium-compact-execution.yml"],["M",".github/workflows/andarium-compact-provider.yml"],["M",".github/workflows/andarium-compact-exposure.yml"],["M",".github/workflows/andarium-compact-admission-review.yml"],["M",".github/workflows/andarium-compact-snapshot.yml"],["M","tools/modal_promotion_guard.py"],["M","tools/modal_compact_conditional_admission.py"],["M","tools/modal_compact_acceptance.py"],["M","tools/test_modal_compact_conditional_admission.py"],["M","docs/MODAL_FREE_CREDIT_REVIEW_HANDOFF.md"],["A","tools/modal_promotion_queue.py"],["A","tools/test_modal_promotion_queue.py"],["A",".github/workflows/andarium-promotion-queue-review.yml"]]}
ORIGINAL_REVIEW=original_spec(47487648462,145572895186,PROMOTED)
LIVE=(
    (47488079549,'andarium-compact-launcher-review.yml',{'review':145574269580}),
    (47488079538,'andarium-compact-conditional-admission-review.yml',{'review':145574269567}),
    (47488079401,'andarium-large-git-inventory-review.yml',{'review':145574268935,'promisor':145574269151}),
    (47488079603,'andarium-compact-admission-review.yml',{'review':145574307868}),
    (47488079404,'andarium-compact-snapshot.yml',{'regression':145574269012}),
    (47488079501,'andarium-compact-acceptance-review.yml',{'review':145574269586}),
    (47488079430,'andarium-compact-activation-review.yml',{'review':145574269112}),
)
CANCELLED=(
    (47488079613,'andarium-compact-orchestration.yml'),
    (47488079528,'andarium-compact-execution.yml'),
    (47488079524,'andarium-compact-provider.yml'),
    (47488079464,'andarium-compact-exposure.yml'),
)
LIVE_MARKER='PROMOTION_EXACT_SUCCESSOR_AND_REVIEW_AUTHENTICATED; HISTORICAL_BODIES_PRESERVED; NO_PROVIDER_ACCESS'
GROUP='  group: andarium-modal-build-readiness\n  cancel-in-progress: false\n'

def candidate(root,source):
    original_candidate(root,PROMOTED)
    if not isinstance(source,str) or not SHA.fullmatch(source) or git(root,'rev-list','--parents','-n','1',source).decode().split()!=[source,PROMOTED]:
        raise ValueError('queue candidate not exact promoted successor')
    rows=git(root,'diff-tree','--no-commit-id','--name-status','--no-renames','-r',source).decode().splitlines()
    if len(rows)!=len(DELTA) or {tuple(x.split('\t')) for x in rows}!=DELTA:
        raise ValueError('queue successor contains unrelated paths')
    if git(root,'ls-tree','--name-only',source,'--',*ABSENT):
        raise ValueError('queue candidate contains owner record')
    for name in QUEUE_FILES:
        old=git(root,'show',PROMOTED+':'+DIR+name).decode()
        new=git(root,'show',source+':'+DIR+name).decode()
        if old.count(GROUP)!=1 or new!=old.replace(GROUP,GROUP+'  queue: max\n'):
            raise ValueError('workflow changed beyond exact queue setting: '+name)

def historical_evidence(deadline,*,fetch=github_read):
    authenticate_review(ORIGINAL_REVIEW,deadline,fetch=fetch,branch=ORIGINAL_BRANCH)
    for rid,name,jobs in LIVE:
        run=RunEvidence(rid,PROMOTED,DIR+name,set(jobs),deadline,fetch)
        for job,jid in jobs.items():
            if run.jobs[job]['id']!=jid:raise ValueError('live promotion job identity differs')
            rows,_=run.markers(job,'Authenticate exact promotion or retain historical review',(LIVE_MARKER,),51)
            if rows!=[LIVE_MARKER]:raise ValueError('live promotion receipt differs')
            steps=run.jobs[job]['steps']
            gate=[i for i,s in enumerate(steps) if s['name']=='Authenticate exact promotion or retain historical review']
            if len(gate)!=1:raise ValueError('live guard step ambiguous')
            later=[s for s in steps[gate[0]+1:] if not s['name'].startswith('Post ') and s['name']!='Complete job']
            if not later or any(s['conclusion']!='skipped' for s in later):
                raise ValueError('historical review body was executed')
        run.meta()
    for rid,name in CANCELLED:
        def get(suffix):
            remaining(deadline)
            raw=fetch('repos/'+REPO+'/actions/runs/'+str(rid)+suffix,1048576,deadline)
            if not isinstance(raw,bytes) or not 0<len(raw)<=1048576:raise ValueError('cancelled evidence outside bound')
            return json.loads(raw)
        run=get('')
        expected={'id':rid,'head_sha':PROMOTED,'head_branch':BRANCH,'path':DIR+name,
                  'event':'push','run_attempt':1,'status':'completed','conclusion':'cancelled'}
        if any(run.get(k)!=v for k,v in expected.items()) or any(run.get(k,{}).get('full_name')!=REPO for k in ('repository','head_repository')):
            raise ValueError('cancelled original run identity differs')
        j=get('/jobs?filter=all&per_page=100')
        if j.get('total_count')!=0 or j.get('jobs')!=[]:raise ValueError('original cancelled run not empty')
        if get('')!=run:raise ValueError('cancelled run metadata drift')

def authenticate_queue(run_id,job_id,source,deadline,*,fetch=github_read):
    run=RunEvidence(run_id,source,DIR+WORKFLOW,set(PROBES)|{'review'},deadline,fetch,branch=QUEUE_BRANCH)
    if run.jobs['review']['id']!=job_id:raise ValueError('queue final review job differs')
    intervals=[]
    for job,name in PROBES.items():
        rows,times=run.markers(job,PROBE_STEP,(PROBE_MARKER,),45)
        if rows!=[PROBE_MARKER+'='+name]:raise ValueError('isolated queue path receipt differs')
        steps=[s for s in run.jobs[job]['steps'] if s['name']==PROBE_STEP]
        start=timestamp(steps[0]['started_at']);end=timestamp(steps[0]['completed_at'])
        j=run.jobs[job]
        job_start=timestamp(j['started_at']);job_end=timestamp(j['completed_at'])
        if not job_start<=start<=end<=job_end or not start<=times[0]<end+timedelta(seconds=1):
            raise ValueError('isolated probe receipt outside job or step')
        intervals.append((job_start,job_end))
    intervals.sort()
    if any(a[1]>b[0] for a,b in zip(intervals,intervals[1:])):
        raise ValueError('isolated serialized probe execution overlapped')
    rows,times=run.markers('review',STEP,MARKERS,181)
    if tuple(rows)!=MARKERS or any(end>times[0] for _,end in intervals):
        raise ValueError('queue final review receipt or chronology differs')
    run.meta()
    return run_id

def discover_queue(source,*,fetch_json=None,fetch_evidence=None):
    from modal_compact_launcher import github_json
    fetch_json=github_json if fetch_json is None else fetch_json
    fetch_evidence=github_read if fetch_evidence is None else fetch_evidence
    deadline=monotonic()+40
    rows=fetch_json('repos/'+REPO+'/actions/workflows/'+WORKFLOW+'/runs?event=push&head_sha='+source+'&per_page=100')
    if rows.get('total_count')!=1 or not isinstance(rows.get('workflow_runs'),list) or len(rows['workflow_runs'])!=1:
        raise ValueError('unique isolated queue review required')
    rid=rows['workflow_runs'][0].get('id')
    if type(rid) is not int or rid<=0:raise ValueError('queue review run identity differs')
    raw=fetch_evidence('repos/'+REPO+'/actions/runs/'+str(rid)+'/jobs?filter=all&per_page=100',1048576,deadline)
    if not isinstance(raw,bytes) or not 0<len(raw)<=1048576:raise ValueError('queue jobs outside bound')
    jobs=json.loads(raw)
    if jobs.get('total_count')!=5 or not isinstance(jobs.get('jobs'),list) or len(jobs['jobs'])!=5:
        raise ValueError('queue review inventory differs')
    matches=[j['id'] for j in jobs['jobs'] if j.get('name')=='review']
    if len(matches)!=1:raise ValueError('queue review job ambiguous')
    return authenticate_queue(rid,matches[0],source,deadline,fetch=fetch_evidence)
