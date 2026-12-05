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
from modal_promotion_guard import push_filters,JOBS,DIR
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
    assert len(workflows)==98
    changes=git(root,'diff','--name-only','--no-renames',REJECTED,source).decode().splitlines()
    def classify(paths):
        found=set()
        for p in workflows:
            filters=push_filters(git(root,'show',source+':'+p).decode())
            if filters and PRODUCTION in filters['branches'] and any(re.fullmatch(re.escape(v).replace(r'\*','[^/]*'),c) for v in filters['paths'] for c in paths):
                found.add(p.removeprefix(DIR))
        return found
    assert classify(changes)=={'andarium-compact-launcher-review.yml','andarium-compact-conditional-admission-review.yml'}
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
        checkout(source)
        reject(lambda:route(repo,env_for(source,REJECTED)))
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
    print(MARKERS[0],flush=True)

if __name__=='__main__':main()
