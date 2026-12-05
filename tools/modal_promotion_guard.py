"""Exact source-promotion compatibility. Git and GitHub evidence only.

Keep historical job identities and their original review bodies. Only the exact
reviewed multi-commit fast-forward may use the replacement evidence route.
Never grants owner consent, provider access, preparation, or recovery.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from time import monotonic

BASE='a715fbc93a111a9d6cc29b9cc024d74e74990399'
RUNTIME='3eb72f835689c6babf61668296ed405df1510e3f'
BRANCH='build/modal-android17-readiness'
REVIEW_BRANCH='review/modal-promotion-compatibility-20261204'
WORKFLOW='andarium-promotion-compatibility-review.yml'
STEP='Verify exact promotion routes and preserved admission evidence'
MARKER='PROMOTION_ALL_WORKFLOW_TRIGGERS_AND_EXACT_ROUTE_PASS; NO_PROVIDER_ACCESS'
MARKERS=(MARKER,'COMPACT_CONDITIONAL_ADMISSION_GATES_PASS; NO_PROVIDER_ACCESS',
         'RUNTIME_EXACT_GUEST_SOURCE_BINDING_PASS; NO_PROVIDER_ACCESS',
         'COMPACT_PRIOR_ACTIVATION_REVIEWS_AUTHENTICATED; PRODUCTION_LOCK_PRESERVED')
REPO='SeanEmcee/SeanEmcee-Andarium-Red'
DIR='.github/workflows/'
JOBS={"andarium-compact-acceptance-review.yml":["review"],"andarium-compact-activation-review.yml":["review"],"andarium-compact-admission-review.yml":["review"],"andarium-compact-conditional-admission-review.yml":["review"],"andarium-compact-execution.yml":["regression"],"andarium-compact-exposure.yml":["evidence"],"andarium-compact-launcher-review.yml":["review"],"andarium-compact-orchestration.yml":["regression"],"andarium-compact-provider.yml":["regression"],"andarium-compact-snapshot.yml":["regression"],"andarium-large-git-inventory-review.yml":["review","promisor"]}
READONLY_EVIDENCE='andarium-readonly-runtime-evidence.yml'
ABSENT=('docs/modal-preparation-next-authorization.json',
        'docs/modal-compact-sixth-activation-decision.json',
        'docs/modal-compact-sixth-authorization.json',
        'docs/modal-compact-sixth-final-dashboard.json')
DELTA={('M',DIR+n) for n in JOBS}|{
    ('A','tools/modal_promotion_guard.py'),
    ('A','tools/test_modal_promotion_guard.py'),
    ('A',DIR+WORKFLOW),
    ('M','tools/modal_compact_conditional_admission.py'),
    ('M','tools/modal_compact_activation_review.py'),
    ('M','tools/test_modal_compact_conditional_admission.py'),
    ('M','docs/MODAL_FREE_CREDIT_REVIEW_HANDOFF.md')}
SHA=re.compile(r'[0-9a-f]{40}\Z')

def git(root,*args):
    return subprocess.check_output(['git','-C',str(root),*args],
        stdin=subprocess.DEVNULL,timeout=15)

def one(s,old,new):
    if s.count(old)!=1:raise ValueError('historical workflow anchor differs')
    return s.replace(old,new)

def wrapped(text,name):
    if name not in JOBS and name!=READONLY_EVIDENCE:raise ValueError('unreviewed historical workflow')
    if '\n  actions: read\n' not in text:
        text=one(text,'permissions:\n  contents: read\n',
                 'permissions:\n  contents: read\n  actions: read\n')
    lines=text.splitlines(keepends=True)
    result=[]; i=0; routes=0
    while i<len(lines):
        if not lines[i].startswith('      - '):
            result.append(lines[i]);i+=1;continue
        end=i+1
        while end<len(lines) and not re.match(r'^ {0,6}\S',lines[end]):end+=1
        block=lines[i:end]
        if block[0]=='      - uses: actions/checkout@v4\n':
            if '          fetch-depth: 0\n' not in block or '          persist-credentials: false\n' not in block:
                raise ValueError('historical checkout contract differs')
            result.extend(block)
            result.append("      - name: Authenticate exact promotion or retain historical review\n"
                "        id: promotion_gate\n"
                "        env:\n"
                "          GH_TOKEN: ${{ github.token }}\n"
                "        run: timeout 50s python3 -B tools/modal_promotion_guard.py --route "+name+"\n")
            routes+=1
        else:
            condition=[j for j,line in enumerate(block) if line.startswith('        if: ')]
            if condition:
                if len(condition)!=1 or block[condition[0]]!='        if: ${{ !cancelled() }}\n':
                    raise ValueError('unreviewed historical step condition')
                block[condition[0]]="        if: ${{ steps.promotion_gate.outputs.route == 'historical' && !cancelled() }}\n"
            else:block.insert(1,"        if: steps.promotion_gate.outputs.route == 'historical'\n")
            result.extend(block)
        i=end
    if routes!=(1 if name==READONLY_EVIDENCE else len(JOBS[name])):raise ValueError('historical job inventory differs')
    return ''.join(result)

def values(raw):
    if not raw.startswith('[') or not raw.endswith(']'):
        raise ValueError('unreviewed trigger list')
    result=[x.strip().strip("'\x22") for x in raw[1:-1].split(',')]
    if not result or any(not re.fullmatch(r'[A-Za-z0-9_./*\-]+',x) or '**' in x for x in result):
        raise ValueError('unsupported trigger pattern')
    return result

def push_filters(text):
    # Deliberately only support the exact simple YAML trigger shapes in this
    # repository. Unknown events, filter constructs or globs fail closed.
    lines=text.splitlines()
    starts=[i for i,l in enumerate(lines) if l=='on:']
    if len(starts)!=1:raise ValueError('workflow trigger header differs')
    i=starts[0]+1; block=[]
    while i<len(lines) and (not lines[i] or lines[i].startswith((' ','#'))):
        block.append(lines[i]);i+=1
    events=[l.strip().removesuffix(':') for l in block if re.fullmatch(r'  [a-z_]+:',l)]
    if not events or len(set(events))!=len(events) or set(events)-{'push','workflow_dispatch'}:
        raise ValueError('unreviewed workflow event')
    if 'push' not in events:return None
    start=block.index('  push:')+1; fields={}; i=start
    while i<len(block) and not re.match(r'^  \S',block[i]):
        line=block[i]
        if not line.strip() or line.lstrip().startswith('#'):i+=1;continue
        m=re.fullmatch(r'    (branches|paths):(?: (.*))?',line)
        if not m or m[1] in fields:raise ValueError('unknown push filter')
        key,raw=m.groups()
        if raw is not None:fields[key]=values(raw);i+=1
        else:
            arr=[];i+=1
            while i<len(block) and block[i].startswith('      - '):
                arr+=values('['+block[i][8:]+']');i+=1
            if not arr:raise ValueError('empty push filter')
            fields[key]=arr
    if set(fields)!={'branches','paths'} or any('*' in b for b in fields['branches']):
        raise ValueError('unreviewed branch filter')
    return fields

def classify(root,source):
    changed=git(root,'diff','--name-only','--no-renames',BASE,source).decode().splitlines()
    if not changed or len(changed)>300:raise ValueError('promotion diff exceeds GitHub path evaluation bound')
    paths=git(root,'ls-tree','-r','--name-only',source,'--',DIR).decode().splitlines()
    if len(paths)!=len(set(paths)) or any(not re.fullmatch(r'\.github/workflows/[A-Za-z0-9_.-]+\.ya?ml',p) for p in paths):
        raise ValueError('workflow inventory differs')
    rows={}
    for path in paths:
        f=push_filters(git(root,'show',source+':'+path).decode())
        if f is None:result='manual-only'
        elif BRANCH not in f['branches']:result='branch-excluded'
        elif any(re.fullmatch(re.escape(pattern).replace(r'\*','[^/]*'),p)
                 for pattern in f['paths'] for p in changed):result='matches'
        else:result='paths-excluded'
        rows[path.removeprefix(DIR)]=result
    return rows

def validate_candidate(root,source):
    if not isinstance(source,str) or not SHA.fullmatch(source) or git(root,'rev-list','--parents','-n','1',source).decode().split()!=[source,RUNTIME]:
        raise ValueError('promotion candidate not exact runtime successor')
    delta=git(root,'diff-tree','--no-commit-id','--name-status','--no-renames','-r',source).decode().splitlines()
    if len(delta)!=len(DELTA) or {tuple(line.split('\t')) for line in delta}!=DELTA:
        raise ValueError('promotion candidate contains unreviewed paths')
    if git(root,'ls-tree','--name-only',source,'--',*ABSENT):
        raise ValueError('promotion candidate contains owner record')
    for name in JOBS:
        old=git(root,'show',RUNTIME+':'+DIR+name).decode()
        new=git(root,'show',source+':'+DIR+name).decode()
        if new!=wrapped(old,name):raise ValueError('historical workflow changed beyond exact route: '+name)
    # Full trigger classification is performed by the mandatory isolated
    # review at this exact SHA. All other workflow bytes are immutable by
    # the exact direct-parent delta above. Do not repeat 191 Git reads on
    # each deadline-sensitive production identity recheck.

def review_spec(run_id,job_id,source):
    return run_id,job_id,source,WORKFLOW,STEP,MARKERS

def verify_review(source,*,fetch_json=None,fetch_evidence=None):
    from modal_compact_activation_review import authenticate_review,github_read
    from modal_compact_launcher import github_json
    if not SHA.fullmatch(source):raise ValueError('invalid promotion source')
    fetch_json=github_json if fetch_json is None else fetch_json
    fetch_evidence=github_read if fetch_evidence is None else fetch_evidence
    deadline=monotonic()+40
    rows=fetch_json('repos/'+REPO+'/actions/workflows/'+WORKFLOW+'/runs?event=push&head_sha='+source+'&per_page=100')
    if rows.get('total_count')!=1 or not isinstance(rows.get('workflow_runs'),list) or len(rows['workflow_runs'])!=1:
        raise ValueError('unique isolated promotion review required')
    run_id=rows['workflow_runs'][0].get('id')
    if type(run_id) is not int or run_id<=0:raise ValueError('invalid review run identity')
    raw=fetch_evidence('repos/'+REPO+'/actions/runs/'+str(run_id)+'/jobs?filter=all&per_page=100',1048576,deadline)
    if not isinstance(raw,bytes) or not 0<len(raw)<=1048576:raise ValueError('review job response outside bound')
    data=json.loads(raw)
    if data.get('total_count')!=1 or not isinstance(data.get('jobs'),list) or len(data['jobs'])!=1:
        raise ValueError('unique isolated promotion review job required')
    job_id=data['jobs'][0].get('id')
    return authenticate_review(review_spec(run_id,job_id,source),deadline,fetch=fetch_evidence,branch=REVIEW_BRANCH)

def route(root,env,name,*,fetch_json=None,fetch_evidence=None):
    from modal_qualification_admission import check_event
    from modal_compact_conditional_admission import candidate,strict_json
    check_event(env)
    allowed=['evidence'] if name==READONLY_EVIDENCE else JOBS.get(name,[])
    if env.get('GITHUB_JOB') not in allowed:
        raise ValueError('unreviewed historical job identity')
    path=Path(env['GITHUB_EVENT_PATH'])
    if not 0<path.stat().st_size<=8*1024**2:raise ValueError('push event outside bound')
    event=strict_json(path.read_bytes())
    source=env.get('GITHUB_SHA','');before=event.get('before','')
    if not SHA.fullmatch(source) or not isinstance(before,str) or not SHA.fullmatch(before) or before=='0'*40:
        raise ValueError('invalid push identity')
    if (event.get('after'),event.get('ref'),event.get('forced'),event.get('deleted'),event.get('created'))!=(source,'refs/heads/'+BRANCH,False,False,False):
        raise ValueError('not ordinary nonforce branch push')
    if git(root,'rev-parse','HEAD').decode().strip()!=source or git(root,'status','--porcelain','--untracked-files=all'):
        raise ValueError('promotion checkout differs')
    git(root,'merge-base','--is-ancestor',before,source)
    from modal_promotion_queue import PROMOTED,candidate as queue_candidate,discover_queue
    from modal_sixth_rejected_submission import REJECTED,INTEGRATION_BASE,candidate as correction_candidate,authenticate_successor
    from modal_retained_donor_promotion import CONSUMED_SIXTH, LARGE, candidate as donor_candidate, authenticate_candidate
    if before==CONSUMED_SIXTH and name==LARGE:
        donor_candidate(root,source)
        authenticate_candidate(source,monotonic()+40,fetch_json=fetch_json,fetch_evidence=fetch_evidence)
        print('PROMOTION_EXACT_SUCCESSOR_AND_REVIEW_AUTHENTICATED; HISTORICAL_BODIES_PRESERVED; NO_PROVIDER_ACCESS',flush=True)
        return 'promotion'
    if name==READONLY_EVIDENCE and before!=INTEGRATION_BASE:
        return 'historical'
    if before in (REJECTED,INTEGRATION_BASE):
        if git(root,'rev-list','--parents','-n','1',source).decode().split()!=[source,before]:
            raise ValueError('correction promotion must be exact direct successor')
        from modal_compact_activation_review import github_read
        correction_candidate(root,source)
        authenticate_successor(source,monotonic()+40,fetch=github_read if fetch_evidence is None else fetch_evidence)
    elif before==PROMOTED:
        queue_candidate(root,source)
        discover_queue(source,fetch_json=fetch_json,fetch_evidence=fetch_evidence)
    elif before==BASE and git(root,'rev-list','--parents','-n','1',source).decode().split()!=[source,BASE]:
        if source!=PROMOTED:raise ValueError('original promotion cannot be replayed to a different source')
        validate_candidate(root,source)
        verify_review(source,fetch_json=fetch_json,fetch_evidence=fetch_evidence)
    else:
        return 'historical'
    print('PROMOTION_EXACT_SUCCESSOR_AND_REVIEW_AUTHENTICATED; HISTORICAL_BODIES_PRESERVED; NO_PROVIDER_ACCESS',flush=True)
    return 'promotion'

if __name__=='__main__':
    if len(sys.argv)!=3 or sys.argv[1]!='--route':raise SystemExit('explicit historical job route required')
    result=route(Path(__file__).resolve().parent.parent,os.environ,sys.argv[2])
    with open(os.environ['GITHUB_OUTPUT'],'a',encoding='utf-8') as out:
        out.write('route='+result+'\n')
