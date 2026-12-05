"""Source-only promotion of the consumed-sixth donor correction; no owner authority."""
import json
import re
from time import monotonic
from modal_promotion_guard import git,DIR,BRANCH,REPO,SHA,push_filters
from modal_authenticated_recovery import github_read,ROOT,META_CAP,LOG_CAP,remaining
from modal_compact_acceptance import timestamp
from datetime import timedelta

CONSUMED_SIXTH='a5e2ca6f8fa4b7d160af94109bf4554d63ca359c'
LARGE='andarium-large-git-inventory-review.yml'
REVIEW_BRANCH='review/modal-retained-donor-offline-proof-20261205'
WORKFLOW='andarium-retained-donor-offline-proof-review.yml'
STEP='Qualify existing local donor proof and SDK retry lock'
LEGACY_MARKERS=('DONOR_EXACT_SOURCE_ROUTE_AND_TRIGGER_PASS; NO_PROVIDER_ACCESS',
         'DONOR_READ_ONLY_INSPECTION_CONTRACT_PASS; NO_PROVIDER_ACCESS',
         'DONOR_HISTORICAL_REVIEW_RECEIPTS_AUTHENTICATED; NO_PROVIDER_ACCESS',
         'DONOR_RESOURCE_SEPARATED_INSPECTION_PASS; NO_PROVIDER_ACCESS',
         'DONOR_PINNED_SDK_SOURCE_CONTRACT_PASS; LIVE_TRANSFER_LOCK_PRESERVED',
         'DONOR_INDEPENDENT_MANIFEST_AND_RAW_TREE_PROOF_PASS; NO_PROVIDER_ACCESS',
         'DONOR_SDK_REQUEST_PATH_AUDIT_PASS; LIVE_TRANSFER_LOCK_PRESERVED')
SINGLE_MARKERS=('DONOR_EXACT_SOURCE_ROUTE_AND_TRIGGER_PASS; NO_PROVIDER_ACCESS',
         'DONOR_PREVIOUS_TARGET_AND_REVIEW_AUTHENTICATED; NO_PROVIDER_ACCESS',
         'DONOR_EXACT_SINGLE_FILE_CONTRACT_PASS; NO_PROVIDER_ACCESS',
         'DONOR_SDK_TRANSPORT_LIMITS_AUDITED; LIVE_TRANSFER_LOCK_PRESERVED')
MARKERS=('DONOR_EXACT_SOURCE_ROUTE_AND_TRIGGER_PASS; NO_PROVIDER_ACCESS',
         'DONOR_SINGLE_FILE_RECEIPT_AUTHENTICATED; NO_PROVIDER_ACCESS',
         'DONOR_LOCAL_READONLY_EXACT_PROOF_PASS; NO_PROVIDER_ACCESS',
         'DONOR_SDK_RETRY_CONFIGURATION_AUDIT_PASS; LIVE_TRANSFER_LOCK_PRESERVED')
OLD=(
(47496794601,145601635399,'80bd91e184f793b4608ae265d57f1afe8e4bb845','review/modal-retained-git-donor-20261205','andarium-retained-git-donor-review.yml','Preserve all owner and execution records and reproduce retained object failure',('ACTUAL_GIT_MISSING_DONOR_REPORT_REPRODUCED fixture_objects=2490; PRODUCTION_DONOR_UNINSPECTED','PINNED_DONOR_CHECKOUT_EXACT_SHA_AND_READBACK_PASS; NO_PROVIDER_ACCESS','DONOR_WRONG_TYPE_HASH_SYMLINK_AND_BYTE_BUDGET_REJECTION_PASS; NO_PROVIDER_ACCESS')),
(47497082978,145602494674,'4b705e68ac5025ba8e8ec056bc3ddbd3bebea8a0','review/modal-retained-git-donor-scale-20261205','andarium-retained-git-donor-scale-review.yml','Qualify full-scale exact pinned bytes and preserve execution lock',('EXACT_PRODUCTION_TRIGGER_INVENTORY=["andarium-large-git-inventory-review.yml"]','EXACT_HASH_NESTED_READONLY_MOUNT_REJECTED; NO_PROVIDER_ACCESS','ACTUAL_FULL_2490_BLOB_DELIVERY_PASS objects=2490 bytes=6301970 seconds=7.630','DONOR_COMPONENT_AND_ABSOLUTE_DEADLINE_GATES_PASS; NO_PROVIDER_ACCESS')))
PREVIOUS=(47497508142,145603825015,'6733043775402e42f672d3e867db2ab3c016ca73','review/modal-retained-donor-routing-20261205','andarium-retained-donor-routing-review.yml','Qualify donor source routing and bounded read-only inspection',LEGACY_MARKERS[:3])
CREDIT=(47498741140,145607703247,'f0062e5c3177c4e7eb87df22bf28ba5b5d1f6442','review/modal-retained-donor-credit-20261205','andarium-retained-donor-credit-review.yml','Qualify resource-separated inspection and exact SDK transport limitations',LEGACY_MARKERS[:5])
TARGET=(47499437459,145609904501,'c3f0e2063b84ef88bbf66be49330f7c378830b92','review/modal-retained-donor-target-20261205','andarium-retained-donor-target-review.yml','Qualify independent donor target and inspect pinned SDK transport',LEGACY_MARKERS)
SINGLE=(47499843981,145611155826,'c52ab470c2841199e941936a1c6aea0bda20e4e7','review/modal-retained-donor-single-file-20261205','andarium-retained-donor-single-file-review.yml','Qualify minimum-scope exact donor inspection',SINGLE_MARKERS)
DELTA={('A',DIR+'andarium-retained-git-donor-review.yml'),('A',DIR+'andarium-retained-git-donor-scale-review.yml'),('A',DIR+WORKFLOW),('M','docs/MODAL_FREE_CREDIT_REVIEW_HANDOFF.md'),('M','tools/modal_offline_repo.py'),('M','tools/modal_promotion_guard.py'),('A','tools/test_modal_retained_git_donor.py'),('A','tools/test_modal_retained_git_donor_scale.py'),('A','tools/modal_retained_donor_promotion.py'),('A','tools/modal_retained_donor_inspection.py'),('A','tools/test_modal_retained_donor_promotion.py'),('A',DIR+'andarium-retained-donor-routing-review.yml'),('A','tools/test_modal_retained_donor_credit.py'),('A',DIR+'andarium-retained-donor-credit-review.yml'),('A','tools/modal_retained_donor_target.py'),('A','tools/test_modal_retained_donor_target.py'),('A',DIR+'andarium-retained-donor-target-review.yml'),('A','tools/test_modal_retained_donor_single_file.py'),('A',DIR+'andarium-retained-donor-single-file-review.yml'),('A','tools/test_modal_retained_donor_offline_proof.py')}

def candidate(root,source):
    if not SHA.fullmatch(source) or git(root,'rev-list','--parents','-n','1',source).decode().split()!=[source,CONSUMED_SIXTH]:
        raise ValueError('donor promotion must be direct consumed-sixth successor')
    rows=git(root,'diff-tree','--no-commit-id','--name-status','--no-renames','-r',source).decode().splitlines()
    if len(rows)!=len(DELTA) or {tuple(row.split('\t')) for row in rows}!=DELTA:
        raise ValueError('donor source delta differs')
    # The historical workflow was already wrapped; never change its bytes.
    if git(root,'show',source+':'+DIR+LARGE)!=git(root,'show',CONSUMED_SIXTH+':'+DIR+LARGE):
        raise ValueError('historical large-Git workflow differs')
    # Preserve the exact tested donor implementation and earlier fixtures.
    for p in ('tools/modal_offline_repo.py','tools/test_modal_retained_git_donor.py','tools/test_modal_retained_git_donor_scale.py',DIR+'andarium-retained-git-donor-review.yml',DIR+'andarium-retained-git-donor-scale-review.yml'):
        if git(root,'show',source+':'+p)!=git(root,'show',OLD[1][2]+':'+p):
            raise ValueError('qualified donor source differs: '+p)

def triggers(root,source):
    candidate(root,source)
    paths=git(root,'ls-tree','-r','--name-only',source,'--',DIR).decode().splitlines()
    if len(paths)!=106 or len(set(paths))!=106:raise ValueError('workflow inventory differs')
    changed=[p for _,p in DELTA]
    def matches(branch):
        result=[]
        for path in paths:
            f=push_filters(git(root,'show',source+':'+path).decode())
            if f and branch in f['branches'] and any(re.fullmatch(re.escape(p).replace(r'\*','[^/]*'),c) for p in f['paths'] for c in changed):
                result.append(path.removeprefix(DIR))
        return sorted(result)
    if matches(BRANCH)!=[LARGE] or matches(REVIEW_BRANCH)!=[WORKFLOW]:
        raise ValueError('unexpected production or review triggers: '+repr((matches(BRANCH),matches(REVIEW_BRANCH))))

def evidence(spec,deadline,fetch):
    rid,jid,source,branch,wf,step,markers=spec
    def get(path,cap):
        remaining(deadline)
        raw=fetch(ROOT+path,cap,deadline)
        remaining(deadline)
        if not isinstance(raw,bytes) or not 0<len(raw)<=cap:raise ValueError('evidence byte bound')
        return raw
    def meta():
        data=json.loads(get('runs/'+str(rid),META_CAP))
        expected={'id':rid,'head_sha':source,'head_branch':branch,'event':'push','run_attempt':1,'status':'completed','conclusion':'success','path':DIR+wf}
        if any(data.get(k)!=v for k,v in expected.items()) or any(data.get(k,{}).get('full_name')!=REPO for k in ('repository','head_repository')):
            raise ValueError('exact first successful donor review required')
        return data
    first=meta()
    data=json.loads(get('runs/'+str(rid)+'/jobs?filter=all&per_page=100',META_CAP))
    if data.get('total_count')!=1 or not isinstance(data.get('jobs'),list) or len(data['jobs'])!=1:raise ValueError('donor job inventory differs')
    j=data['jobs'][0]
    expected={'id':jid,'run_id':rid,'head_sha':source,'run_attempt':1,'name':'review','status':'completed','conclusion':'success'}
    if any(j.get(k)!=v for k,v in expected.items()):raise ValueError('donor review job identity differs')
    steps=[s for s in j.get('steps',[]) if s.get('name')==step]
    if len(steps)!=1 or steps[0].get('status')!='completed' or steps[0].get('conclusion')!='success':raise ValueError('donor review step failed')
    start,end=(timestamp(steps[0][k]) for k in ('started_at','completed_at'))
    if not start<=end<=start+timedelta(minutes=5):raise ValueError('donor review interval differs')
    found=[];times=[]
    for line in get('jobs/'+str(jid)+'/logs',LOG_CAP).decode('utf-8-sig').splitlines():
        ts,sep,body=line.partition(' ')
        if sep and body in markers:
            t=timestamp(ts)
            if not start<=t<end+timedelta(seconds=1):raise ValueError('donor marker outside review')
            found.append(body);times.append(t)
    if tuple(found)!=markers or times!=sorted(set(times)) or meta()!=first:raise ValueError('donor review receipts differ')
    return rid

def historical(deadline,*,fetch=github_read):
    for spec in (*OLD,PREVIOUS,CREDIT,TARGET,SINGLE):evidence(spec,deadline,fetch)
    # The actual public tree proof was in a separate successful step.
    from modal_retained_donor_target import EXACT_TREE_PROOF
    rid,jid=TARGET[:2]
    jobs=json.loads(fetch(ROOT+'runs/'+str(rid)+'/jobs?filter=all&per_page=100',META_CAP,deadline))
    job=jobs['jobs'][0]
    steps=[s for s in job['steps'] if s.get('name')=='Optional independent public upstream tree availability only']
    if len(steps)!=1 or steps[0].get('status')!='completed' or steps[0].get('conclusion')!='success':raise ValueError('actual target proof step unavailable')
    start,end=(timestamp(steps[0][k]) for k in ('started_at','completed_at'))
    rows=[]
    for line in fetch(ROOT+'jobs/'+str(jid)+'/logs',LOG_CAP,deadline).decode('utf-8-sig').splitlines():
        ts,sep,body=line.partition(' ')
        if sep and body.startswith('INDEPENDENT_UPSTREAM_TARGET_PROOF='):
            if not start<=timestamp(ts)<end+timedelta(seconds=1):raise ValueError('target proof outside actual step')
            rows.append(json.loads(body.split('=',1)[1]))
    if rows!=[EXACT_TREE_PROOF]:raise ValueError('actual target receipt differs')
    from modal_retained_donor_target import EXACT_REFERENCE_PROOF
    rid,jid=SINGLE[:2]
    jobs=json.loads(fetch(ROOT+'runs/'+str(rid)+'/jobs?filter=all&per_page=100',META_CAP,deadline))
    steps=[s for s in jobs['jobs'][0]['steps'] if s.get('name')==SINGLE[5]]
    if len(steps)!=1 or steps[0].get('conclusion')!='success':raise ValueError('single file receipt step unavailable')
    start,end=(timestamp(steps[0][k]) for k in ('started_at','completed_at'))
    refs=[]
    for line in fetch(ROOT+'jobs/'+str(jid)+'/logs',LOG_CAP,deadline).decode('utf-8-sig').splitlines():
        ts,sep,body=line.partition(' ')
        if sep and body.startswith('EXACT_PUBLIC_BLOB_RECEIPT='):
            if not start<=timestamp(ts)<end+timedelta(seconds=1):raise ValueError('reference receipt outside actual step')
            refs.append(json.loads(body.split('=',1)[1]))
    if refs!=[EXACT_REFERENCE_PROOF]:raise ValueError('exact public reference receipt differs')

def authenticate_candidate(source,deadline,*,fetch_json=None,fetch_evidence=None):
    from modal_compact_launcher import github_json
    fetch_json=github_json if fetch_json is None else fetch_json
    fetch=github_read if fetch_evidence is None else fetch_evidence
    if not SHA.fullmatch(source):raise ValueError('invalid donor source')
    rows=fetch_json(ROOT+'workflows/'+WORKFLOW+'/runs?event=push&head_sha='+source+'&per_page=100')
    if rows.get('total_count')!=1 or not isinstance(rows.get('workflow_runs'),list) or len(rows['workflow_runs'])!=1:raise ValueError('unique donor review required')
    rid=rows['workflow_runs'][0].get('id')
    if type(rid) is not int or rid<=0:raise ValueError('invalid donor run identity')
    raw=fetch(ROOT+'runs/'+str(rid)+'/jobs?filter=all&per_page=100',META_CAP,deadline)
    if not isinstance(raw,bytes) or not 0<len(raw)<=META_CAP:raise ValueError('donor job byte bound')
    jobs=json.loads(raw)
    if jobs.get('total_count')!=1 or not isinstance(jobs.get('jobs'),list) or len(jobs['jobs'])!=1:raise ValueError('unique donor job required')
    jid=jobs['jobs'][0].get('id')
    if type(jid) is not int or jid<=0:raise ValueError('invalid donor job identity')
    # New review authenticates historical evidence independently before emitting its final marker.
    return evidence((rid,jid,source,REVIEW_BRANCH,WORKFLOW,STEP,MARKERS),deadline,fetch)
