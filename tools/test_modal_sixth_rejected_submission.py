"""Network-isolated real Git fixtures for the exact rejected owner submission."""
import json
from datetime import datetime,timezone,timedelta
from pathlib import Path
import subprocess
import tempfile
from unittest.mock import patch
from modal_sixth_rejected_submission import *
from modal_compact_launcher import route,dispatch
from modal_compact_conditional_admission import identity,conditional_admission,fresh_window
from modal_compact_provider import reviewed_approval
from modal_compact_topology import CompactCapacity
from modal_compact_completion import check_sixth_dashboard
from modal_promotion_guard import push_filters,JOBS,DIR,READONLY_EVIDENCE,wrapped,route as promotion_route
import modal_compact_conditional_admission as admission

def reject(fn):
    try:fn()
    except (ValueError,KeyError,TypeError,subprocess.CalledProcessError,TimeoutError):return
    raise AssertionError('invalid recovery accepted')

def main():
    root=Path(__file__).resolve().parent.parent
    source=git(root,'rev-parse','HEAD').decode().strip()
    candidate(root,source)
    reject(lambda:candidate(root,REJECTED))
    # Check every actual trigger for the source promotion and owner-only push.
    workflows=git(root,'ls-tree','-r','--name-only',source,'--',DIR).decode().splitlines()
    assert len(workflows)==99
    changes=git(root,'diff','--name-only','--no-renames',INTEGRATION_BASE,source).decode().splitlines()
    def classify(paths):
        found=set()
        for p in workflows:
            filters=push_filters(git(root,'show',source+':'+p).decode())
            if filters and PRODUCTION in filters['branches'] and any(re.fullmatch(re.escape(v).replace(r'\*','[^/]*'),c) for v in filters['paths'] for c in paths):
                found.add(p.removeprefix(DIR))
        return found
    affected=classify(changes)
    assert affected=={READONLY_EVIDENCE},affected
    old=git(root,'show',INTEGRATION_BASE+':'+DIR+READONLY_EVIDENCE).decode()
    new=git(root,'show',source+':'+DIR+READONLY_EVIDENCE).decode()
    assert new==wrapped(old,READONLY_EVIDENCE)
    print('INTEGRATION_PRODUCTION_TRIGGER_INVENTORY='+json.dumps(sorted(affected)),flush=True)
    isolated=set()
    for path in workflows:
        f=push_filters(git(root,'show',source+':'+path).decode())
        if f and INTEGRATION_BRANCH in f['branches'] and any(re.fullmatch(re.escape(v).replace(r'\*','[^/]*'),c) for v in f['paths'] for c in changes):
            isolated.add(path.removeprefix(DIR))
    assert isolated=={INTEGRATION_WORKFLOW},isolated
    assert classify([CORRECTION])=={'andarium-compact-preparation-once.yml'}
    with tempfile.TemporaryDirectory(prefix='sixth-rejected-') as td:
        repo=Path(td)/'repo';event=Path(td)/'event.json'
        subprocess.run(['git','clone','--quiet','--shared','--no-checkout',str(root),str(repo)],check=True,timeout=20)
        git(repo,'config','user.name','Local fixture');git(repo,'config','user.email','fixture@example.invalid')
        def checkout(s):git(repo,'checkout','--quiet','--detach',s)
        def env_for(current,parent):
            e={'GITHUB_ACTIONS':'true','GITHUB_REPOSITORY':REPO,'GITHUB_REF':'refs/heads/'+PRODUCTION,
               'GITHUB_EVENT_NAME':'push','GITHUB_RUN_ATTEMPT':'1','GITHUB_EVENT_PATH':str(event),
               'GITHUB_SHA':current,'GITHUB_RUN_ID':'1234','GITHUB_ACTOR':'SeanEmcee','GITHUB_TRIGGERING_ACTOR':'SeanEmcee'}
            event.write_text(json.dumps({'before':parent,'after':current,'ref':e['GITHUB_REF'],'forced':False,'deleted':False,'created':False,'sender':{'login':'SeanEmcee'}}))
            return e
        def add(path,doc):
            (repo/path).write_text(json.dumps(doc))
            git(repo,'add',path);git(repo,'commit','--quiet','-m','fixture only')
            return git(repo,'rev-parse','HEAD').decode().strip()
        def setup(doc):
            checkout(source)
            current=add(CORRECTION,doc)
            return current,env_for(current,source)
        checkout(REJECTED)
        original=json.loads((repo/ORIGINAL).read_bytes())
        reject(lambda:route(repo,env_for(REJECTED,ACTIVATION)))
        checkout(INTEGRATION_BASE)
        candidate(repo,INTEGRATION_BASE)
        old_doc=json.loads(json.dumps(original));old_doc['reviewed_source']=INTEGRATION_BASE
        old_doc['dashboard']['observed_utc']=datetime.now(timezone.utc).isoformat()
        old_owner=add(CORRECTION,old_doc)
        reject(lambda:route(repo,env_for(old_owner,INTEGRATION_BASE)))
        checkout(source)
        reject(lambda:route(repo,env_for(source,INTEGRATION_BASE)))
        promotion_env=env_for(source,INTEGRATION_BASE)|{'GITHUB_JOB':'evidence'}
        with patch('modal_sixth_rejected_submission.authenticate_successor') as review:
            assert promotion_route(repo,promotion_env,READONLY_EVIDENCE)=='promotion'
            assert review.call_count==1 and review.call_args.args[0]==source
            review.side_effect=ValueError('unqualified review')
            reject(lambda:promotion_route(repo,promotion_env,READONLY_EVIDENCE))
        reject(lambda:promotion_route(repo,promotion_env|{'GITHUB_JOB':'prepare'},READONLY_EVIDENCE))
        reject(lambda:promotion_route(repo,promotion_env|{'GITHUB_RUN_ATTEMPT':'2'},READONLY_EVIDENCE))
        assert promotion_route(repo,env_for(source,REJECTED)|{'GITHUB_JOB':'evidence'},READONLY_EVIDENCE)=='historical'
        git(repo,'commit','--quiet','--allow-empty','-m','unreviewed descendant')
        unreviewed=git(repo,'rev-parse','HEAD').decode().strip()
        reject(lambda:candidate(repo,unreviewed))
        checkout(source)
        doc=json.loads(json.dumps(original));doc['reviewed_source']=source
        doc['dashboard']['observed_utc']=datetime.now(timezone.utc).isoformat()
        current,env=setup(doc)
        def fetch(path):
            if '/actions/workflows/' in path:
                return {'total_count':1,'workflow_runs':[{'id':1234,'run_attempt':1,'head_sha':current,'head_branch':PRODUCTION,'event':'push','path':'.github/workflows/andarium-compact-preparation-once.yml','status':'in_progress','repository':{'full_name':REPO},'head_repository':{'full_name':REPO},'actor':{'login':'SeanEmcee'},'triggering_actor':{'login':'SeanEmcee'}}]}
            if '/git/ref/heads/' in path:
                return {'ref':'refs/heads/'+PRODUCTION,'object':{'sha':current,'type':'commit'}}
            raise AssertionError('unexpected metadata route')
        assert route(repo,env)=='prepare'
        approved,plan,sha=reviewed_approval(repo,env)
        assert approved==doc and sha==current and plan==CompactCapacity(**doc['capacity'])
        proof,d,_,_=identity(repo,env,fetch=fetch)
        assert proof['decision_sha']==ACTIVATION and proof['candidate_sha']==QUALIFIED and proof['authorization_sha']==current
        assert authorization_commit_path(repo,current)==CORRECTION
        fresh_window(doc,plan)
        # Retain all existing historical authentication calls, then require
        # new exact successor review; mock network evidence only.
        with patch.object(admission,'authenticate_review') as historical,patch.object(admission,'authenticate_retry_evidence') as retry,patch.object(admission,'authenticate_queue') as queue,patch('modal_sixth_rejected_submission.authenticate_successor') as correction:
            assert conditional_admission(repo,env,fetch=fetch)==proof
            assert historical.call_count==len(admission.PRIOR)+2 and retry.call_count==1 and queue.call_count==1
            assert correction.call_count==1 and correction.call_args.args[0]==source
            correction.side_effect=ValueError('review rejected')
            reject(lambda:conditional_admission(repo,env,fetch=fetch))
        reject(lambda:identity(repo,env|{'GITHUB_ACTOR':'other'},fetch=fetch))
        reject(lambda:identity(repo,env|{'GITHUB_RUN_ATTEMPT':'2'},fetch=fetch))
        for key,value in (('reviewed_source',ACTIVATION),('max_credit_usd',3),('max_seconds',1201),('authorized_vm_count',2),('out_of_pocket_limit_usd',1)):
            cur,e=setup(doc|{key:value});reject(lambda:route(repo,e))
        for value in ('REPLACE_WITH_FRESH_UTC_TIME','2020-01-01T00:00:00Z'):
            altered=json.loads(json.dumps(doc));altered['dashboard']['observed_utc']=value
            cur,e=setup(altered)
            if value.startswith('REPLACE'):reject(lambda:route(repo,e))
            else:reject(lambda:fresh_window(altered,CompactCapacity(**altered['capacity'])))
        current,env=setup(doc)
        (repo/ORIGINAL).write_text('{}')
        git(repo,'add',ORIGINAL);git(repo,'commit','--quiet','-m','reject mutation')
        cur=git(repo,'rev-parse','HEAD').decode().strip()
        reject(lambda:route(repo,env_for(cur,current)))
        reject(lambda:authorization_commit_path(repo,cur))
    # Execute the real transport, mocking only its bounded gh subprocess.
    import modal_authenticated_recovery as auth
    from types import SimpleNamespace
    prefix='repos/'+REPO+'/actions/'
    endpoint=lambda w:prefix+'workflows/'+w+'/runs?event=push&head_sha='+source+'&per_page=100'
    with patch.object(auth.subprocess,'run',return_value=SimpleNamespace(stdout=b'{}')) as proc:
        for w in (WORKFLOW,INTEGRATION_WORKFLOW):
            assert auth.github_read(endpoint(w),1024,monotonic()+20)==b'{}'
            assert proc.call_args.args[0]==['gh','api','--hostname','github.com','--method','GET',endpoint(w)]
        for suffix in ('runs/123','runs/123/jobs?filter=all&per_page=100','jobs/123/logs'):
            assert auth.github_read(prefix+suffix,1024,monotonic()+20)==b'{}'
        for bad in (endpoint('unreviewed.yml'),endpoint(WORKFLOW)+'&page=2',endpoint(WORKFLOW).replace('event=push','event=workflow_dispatch'),endpoint(WORKFLOW).replace(source,'0'*39),endpoint(WORKFLOW).replace(REPO,'other/repo')):
            proc.reset_mock()
            reject(lambda:auth.github_read(bad,1024,monotonic()+20))
            proc.assert_not_called()
        proc.reset_mock()
        reject(lambda:auth.github_read(endpoint(WORKFLOW),1024,monotonic()-1))
        proc.assert_not_called()
        reject(lambda:auth.github_read(endpoint(WORKFLOW),1,monotonic()+20))
    with patch.object(auth.subprocess,'run',side_effect=subprocess.CalledProcessError(1,['gh'])):
        reject(lambda:auth.github_read(endpoint(WORKFLOW),1024,monotonic()+20))
    # Exercise both real RunEvidence routes with bounded synthetic Actions metadata.
    def review_fetch(*,wrong_branch=False,wrong_old_job=False,wrong_run_attempt=False,missing_marker=False):
        specs={
            ORIGINAL_REVIEW_RUN:(INTEGRATION_BASE,WORKFLOW,BRANCH,STEP,MARKERS,ORIGINAL_REVIEW_JOB+(1 if wrong_old_job else 0)),
            222:(source,INTEGRATION_WORKFLOW,INTEGRATION_BRANCH,INTEGRATION_STEP,INTEGRATION_MARKERS,333)}
        def fetch(path,cap,deadline):
            assert monotonic()<deadline and path.startswith(prefix)
            tail=path.removeprefix(prefix)
            if tail==('workflows/'+WORKFLOW+'/runs?event=push&head_sha='+INTEGRATION_BASE+'&per_page=100'):
                return json.dumps({'total_count':1,'workflow_runs':[{'id':ORIGINAL_REVIEW_RUN}]}).encode()
            if tail==('workflows/'+INTEGRATION_WORKFLOW+'/runs?event=push&head_sha='+source+'&per_page=100'):
                return json.dumps({'total_count':1,'workflow_runs':[{'id':222}]}).encode()
            for rid,(sha,wf,branch,step,markers,jid) in specs.items():
                if tail=='runs/'+str(rid):
                    return json.dumps({'id':rid,'head_sha':sha,'path':DIR+wf,'head_branch':PRODUCTION if wrong_branch and rid==222 else branch,'event':'push','run_attempt':2 if wrong_run_attempt and rid==222 else 1,'status':'completed','conclusion':'success','repository':{'full_name':REPO},'head_repository':{'full_name':REPO}}).encode()
                if tail=='runs/'+str(rid)+'/jobs?filter=all&per_page=100':
                    return json.dumps({'total_count':1,'jobs':[{'id':jid,'name':'review','run_id':rid,'head_sha':sha,'run_attempt':1,'status':'completed','conclusion':'success','steps':[{'name':step,'status':'completed','conclusion':'success','started_at':'2026-12-05T07:10:00Z','completed_at':'2026-12-05T07:10:10Z'}]}]}).encode()
                if tail=='jobs/'+str(jid)+'/logs':
                    selected=markers[:-1] if missing_marker and rid==222 else markers
                    return '\n'.join('2026-12-05T07:10:0'+str(i+1)+'Z '+v for i,v in enumerate(selected)).encode()
            raise AssertionError('unexpected authenticated review request: '+path)
        return fetch
    assert authenticate_successor(source,monotonic()+30,fetch=review_fetch())==222
    for invalid in ({'wrong_branch':True},{'wrong_old_job':True},{'wrong_run_attempt':True},{'missing_marker':True}):
        reject(lambda:authenticate_successor(source,monotonic()+30,fetch=review_fetch(**invalid)))
    print(MARKERS[0],flush=True)
    print(INTEGRATION_MARKERS[1],flush=True)

if __name__=='__main__':main()
