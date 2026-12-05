"""Exactly one pre-provider rejection recovery; never a retry of a consumed VM.

The original activation and malformed authorization are immutable. A corrected
owner authorization is a different sole-addition commit, bound to an exact
reviewed source successor. The sixth generation and claim remain unchanged.
"""
import json
from datetime import timedelta
from time import monotonic
from pathlib import Path
import re
import subprocess

REJECTED='53f313371f1cfa5d06672f079cbf1842063b4b4f'
ACTIVATION='0df0bceb9fb1776d23bf2f49c3a3dfd20a91a0bf'
QUALIFIED='0d30cfbda9ff1387a9e7a01d455113b42247fd91'
ORIGINAL='docs/modal-compact-sixth-authorization.json'
CORRECTION='docs/modal-compact-sixth-corrected-authorization.json'
DECISION='docs/modal-compact-sixth-activation-decision.json'
BRANCH='review/modal-sixth-rejected-submission-20261204'
PRODUCTION='build/modal-android17-readiness'
REPO='SeanEmcee/SeanEmcee-Andarium-Red'
WORKFLOW='andarium-sixth-rejected-submission-review.yml'
STEP='Test exact rejected-submission recovery and authenticate no-provider failure'
MARKERS=('SIXTH_REJECTED_SUBMISSION_SOURCE_AND_ROUTE_PASS; NO_PROVIDER_ACCESS',
         'SIXTH_REJECTED_TIMESTAMP_FAILURE_AND_SKIPPED_PREPARE_AUTHENTICATED; NO_PROVIDER_ACCESS')
EXPECTED_DELTA={tuple(x) for x in [["M","tools/modal_compact_provider.py"],["M","tools/modal_compact_launcher.py"],["M","tools/modal_compact_conditional_admission.py"],["M","tools/modal_compact_acceptance.py"],["M","tools/modal_promotion_guard.py"],["M",".github/workflows/andarium-compact-preparation-once.yml"],["M","docs/MODAL_FREE_CREDIT_REVIEW_HANDOFF.md"],["A","tools/modal_sixth_rejected_submission.py"],["A","tools/test_modal_sixth_rejected_submission.py"],["A",".github/workflows/andarium-sixth-rejected-submission-review.yml"]]}
INTEGRATION_BASE='36f949ff8b424c8b2510dd62f305e69b61590baa'
INTEGRATION_BRANCH='review/modal-sixth-evidence-routing-36f949ff-20261205'
INTEGRATION_WORKFLOW='andarium-sixth-evidence-integration-review.yml'
INTEGRATION_STEP='Qualify exact successor and authenticate preserved review'
INTEGRATION_MARKERS=(MARKERS[0], 'SIXTH_EVIDENCE_TRANSPORT_AND_ANCESTRY_PASS; NO_PROVIDER_ACCESS', 'SIXTH_ORIGINAL_REVIEW_REJECTION_AND_READONLY_AUTHENTICATED; NO_PROVIDER_ACCESS')
INTEGRATION_DELTA={tuple(x) for x in [["M","tools/modal_authenticated_recovery.py"],["M","tools/modal_sixth_rejected_submission.py"],["M","tools/modal_compact_acceptance.py"],["M","tools/modal_promotion_guard.py"],["M","tools/test_modal_sixth_rejected_submission.py"],["M","docs/MODAL_FREE_CREDIT_REVIEW_HANDOFF.md"],["A",".github/workflows/andarium-sixth-evidence-integration-review.yml"],["M",".github/workflows/andarium-readonly-runtime-evidence.yml"]]}
ORIGINAL_REVIEW_RUN=47492706943
ORIGINAL_REVIEW_JOB=145588840767
RUN=47491907097
ROUTE_JOB=145586325098
PREPARE_JOB=145586359651
SHA=re.compile(r'[0-9a-f]{40}\Z')

def git(root,*args):
    return subprocess.check_output(['git','-C',str(root),*args],timeout=15,stdin=subprocess.DEVNULL)

def delta(root,source):
    return tuple(git(root,'diff-tree','--no-commit-id','--name-status','--no-renames','-r',source).decode().splitlines())

def rejected_lineage(root,source):
    if git(root,'rev-list','--parents','-n','1',REJECTED).decode().split()!=[REJECTED,ACTIVATION] or delta(root,REJECTED)!=('A\t'+ORIGINAL,):
        raise ValueError('rejected authorization ancestry differs')
    if git(root,'rev-list','--parents','-n','1',ACTIVATION).decode().split()!=[ACTIVATION,QUALIFIED] or delta(root,ACTIVATION)!=('A\t'+DECISION,):
        raise ValueError('original activation ancestry differs')
    git(root,'merge-base','--is-ancestor',REJECTED,source)
    for path in (ORIGINAL,DECISION):
        if git(root,'show',source+':'+path)!=git(root,'show',REJECTED+':'+path):
            raise ValueError('immutable owner or rejection record changed')
    old=json.loads(git(root,'show',REJECTED+':'+ORIGINAL))
    if old.get('reviewed_source')!=ACTIVATION or old.get('dashboard',{}).get('observed_utc')!='REPLACE_WITH_FRESH_UTC_TIME':
        raise ValueError('not the exact rejected timestamp record')

def original_candidate_lineage(root,source):
    if not isinstance(source,str) or not SHA.fullmatch(source) or git(root,'rev-list','--parents','-n','1',source).decode().split()!=[source,REJECTED]:
        raise ValueError('correction source is not exact rejected commit successor')
    rows=delta(root,source)
    if len(rows)!=len(EXPECTED_DELTA) or {tuple(r.split('\t')) for r in rows}!=EXPECTED_DELTA:
        raise ValueError('correction successor has unreviewed source changes')
    rejected_lineage(root,source)
    if git(root,'ls-tree','--name-only',source,'--',CORRECTION,'docs/modal-compact-sixth-final-dashboard.json','docs/modal-preparation-next-authorization.json'):
        raise ValueError('source-only correction contains new owner authority')
    from modal_compact_conditional_admission import candidate as original_candidate
    original_candidate(root,QUALIFIED)

def candidate(root,source):
    if source==INTEGRATION_BASE:
        original_candidate_lineage(root,source)
        return
    if not isinstance(source,str) or not SHA.fullmatch(source) or git(root,'rev-list','--parents','-n','1',source).decode().split()!=[source,INTEGRATION_BASE]:
        raise ValueError('integration source must be exact first correction successor')
    rows=delta(root,source)
    if len(rows)!=len(INTEGRATION_DELTA) or {tuple(r.split('\t')) for r in rows}!=INTEGRATION_DELTA:
        raise ValueError('integration source contains unreviewed changes')
    original_candidate_lineage(root,INTEGRATION_BASE)
    from modal_promotion_guard import wrapped,DIR,READONLY_EVIDENCE
    path=DIR+READONLY_EVIDENCE
    if git(root,'show',source+':'+path).decode()!=wrapped(git(root,'show',INTEGRATION_BASE+':'+path).decode(),READONLY_EVIDENCE):
        raise ValueError('historical read-only workflow body or trigger differs')
    rejected_lineage(root,source)
    if git(root,'ls-tree','--name-only',source,'--',CORRECTION,'docs/modal-compact-sixth-final-dashboard.json','docs/modal-preparation-next-authorization.json'):
        raise ValueError('integration source contains new owner authority')

def authorization_path(root,source,parent,changes):
    if tuple(changes)==('A\t'+CORRECTION,):
        if git(root,'rev-list','--parents','-n','1',source).decode().split()!=[source,parent] or delta(root,source)!=('A\t'+CORRECTION,):
            raise ValueError('correction must be sole direct owner addition')
        if parent==INTEGRATION_BASE:
            raise ValueError('original correction transport failed; integrated successor required')
        candidate(root,parent)
        rejected_lineage(root,source)
        return CORRECTION
    if git(root,'ls-tree','--name-only',source,'--',CORRECTION):
        raise ValueError('correction must be sole addition, never edited or replayed')
    return ORIGINAL

def authorization_commit_path(root,source):
    parents=git(root,'rev-list','--parents','-n','1',source).decode().split()
    if len(parents)!=2 or parents[0]!=source:
        raise ValueError('authorization parent differs')
    rows=delta(root,source)
    path=authorization_path(root,source,parents[1],rows)
    if rows!=('A\t'+path,):
        raise ValueError('not sole preparation authorization addition')
    return path

def verify_rejected_run(deadline,*,fetch=None):
    from modal_authenticated_recovery import github_read,ROOT,META_CAP,LOG_CAP
    from modal_compact_acceptance import timestamp
    from modal_changed_layer import remaining
    fetch=github_read if fetch is None else fetch
    def get(path,cap):
        remaining(deadline)
        raw=fetch(ROOT+path,cap,deadline)
        if not isinstance(raw,bytes) or not 0<len(raw)<=cap:
            raise ValueError('rejected-run evidence outside bound')
        return raw
    path='runs/'+str(RUN)
    run=json.loads(get(path,META_CAP))
    expected={'id':RUN,'head_sha':REJECTED,'head_branch':PRODUCTION,'path':'.github/workflows/andarium-compact-preparation-once.yml',
              'event':'push','run_attempt':1,'status':'completed','conclusion':'failure'}
    if any(run.get(k)!=v for k,v in expected.items()) or any(run.get(k,{}).get('full_name')!=REPO for k in ('repository','head_repository')) or any(run.get(k,{}).get('login')!='SeanEmcee' for k in ('actor','triggering_actor')):
        raise ValueError('original rejected first-push identity differs')
    rows=json.loads(get(path+'/jobs?filter=all&per_page=100',META_CAP))
    if rows.get('total_count')!=2 or not isinstance(rows.get('jobs'),list) or len(rows['jobs'])!=2:
        raise ValueError('rejected job inventory differs')
    jobs={j.get('name'):j for j in rows['jobs']}
    if set(jobs)!={'route','prepare'}:
        raise ValueError('rejected jobs differ')
    for name,jid,outcome in (('route',ROUTE_JOB,'failure'),('prepare',PREPARE_JOB,'skipped')):
        expected={'id':jid,'head_sha':REJECTED,'run_id':RUN,'run_attempt':1,'status':'completed','conclusion':outcome}
        if any(jobs[name].get(k)!=v for k,v in expected.items()):
            raise ValueError('rejected job identity differs')
    if jobs['prepare'].get('steps')!=[]:
        raise ValueError('preparation execution cannot be ruled out')
    steps=[s for s in jobs['route'].get('steps',[]) if s.get('name')=='Classify exact compact authorization push']
    if len(steps)!=1 or any(steps[0].get(k)!=v for k,v in {'number':3,'status':'completed','conclusion':'failure'}.items()):
        raise ValueError('expected route failure missing')
    start=timestamp(steps[0]['started_at']);end=timestamp(steps[0]['completed_at'])+timedelta(seconds=1)
    marker="ValueError: Invalid isoformat string: 'REPLACE_WITH_FRESH_UTC_TIME'"
    found=[]
    for line in get('jobs/'+str(ROUTE_JOB)+'/logs',LOG_CAP).decode('utf-8-sig').splitlines():
        ts,sep,body=line.partition(' ')
        if sep and body==marker:
            found.append(timestamp(ts))
    if len(found)!=1 or not start<=found[0]<end:
        raise ValueError('exact pre-provider timestamp failure not authenticated')
    if json.loads(get(path,META_CAP))!=run:
        raise ValueError('rejected workflow metadata changed')

def authenticate_successor(source,deadline,*,fetch=None):
    from modal_authenticated_recovery import github_read,ROOT,META_CAP
    from modal_compact_acceptance import RunEvidence
    from modal_changed_layer import remaining
    fetch=github_read if fetch is None else fetch
    if not isinstance(source,str) or not SHA.fullmatch(source):
        raise ValueError('exact recovery source required')
    remaining(deadline)
    historical=source==INTEGRATION_BASE
    if not historical:
        # The original review must remain independently authenticated.
        authenticate_successor(INTEGRATION_BASE,deadline,fetch=fetch)
    workflow=WORKFLOW if historical else INTEGRATION_WORKFLOW
    branch=BRANCH if historical else INTEGRATION_BRANCH
    step=STEP if historical else INTEGRATION_STEP
    expected=MARKERS if historical else INTEGRATION_MARKERS
    raw=fetch(ROOT+'workflows/'+workflow+'/runs?event=push&head_sha='+source+'&per_page=100',META_CAP,deadline)
    if not isinstance(raw,bytes) or not 0<len(raw)<=META_CAP:
        raise ValueError('successor workflow inventory outside bound')
    rows=json.loads(raw)
    if rows.get('total_count')!=1 or not isinstance(rows.get('workflow_runs'),list) or len(rows['workflow_runs'])!=1:
        raise ValueError('unique correction source review required')
    rid=rows['workflow_runs'][0].get('id')
    if historical and rid!=ORIGINAL_REVIEW_RUN:
        raise ValueError('original review run identity differs')
    run=RunEvidence(rid,source,'.github/workflows/'+workflow,{'review'},deadline,fetch,branch=branch)
    if historical and run.jobs['review']['id']!=ORIGINAL_REVIEW_JOB:
        raise ValueError('original review job identity differs')
    markers,_=run.markers('review',step,expected,181)
    if tuple(markers)!=expected:
        raise ValueError('correction review receipts differ')
    run.meta()
    return rid
