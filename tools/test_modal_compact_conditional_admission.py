"""Local Git fixtures and inert GitHub evidence. No provider SDK or credentials."""
from datetime import datetime,timedelta,timezone
import json
import os
from pathlib import Path
import subprocess
import tempfile
from unittest.mock import patch

import modal_compact_conditional_admission as a
import modal_compact_launcher as l
import modal_compact_provider as provider
from modal_compact_completion import EGRESS_METRIC
from modal_compact_topology import CompactCapacity,GIB
from modal_compact_activation_review import ROOT,REPO,BRANCH

def reject(fn):
    try:fn()
    except (ValueError,KeyError,TypeError,subprocess.CalledProcessError,TimeoutError):return
    raise AssertionError('unsafe conditional admission accepted')

def evidence(specs,*,bad=None):
    result={}
    for rid,jid,source,wf,step,markers in specs:
        run={'id':rid,'head_sha':source,'head_branch':a.PROMOTION_BRANCH if wf==a.PROMOTION_WORKFLOW else a.RUNTIME_BRANCH if wf==a.RUNTIME_FINAL_WORKFLOW else BRANCH,'event':'push','run_attempt':1,
             'status':'completed','conclusion':'success','path':'.github/workflows/'+wf,
             'repository':{'full_name':REPO},'head_repository':{'full_name':REPO}}
        if bad==rid:run['conclusion']='failure'
        job={'id':jid,'run_id':rid,'head_sha':source,'run_attempt':1,'name':'review',
             'status':'completed','conclusion':'success','steps':[{'name':step,'number':3,
             'status':'completed','conclusion':'success','started_at':'2026-12-04T21:00:00Z',
             'completed_at':'2026-12-04T21:00:10Z'}]}
        result[ROOT+'runs/'+str(rid)]=json.dumps(run).encode()
        result[ROOT+'runs/'+str(rid)+'/jobs?filter=all&per_page=100']=json.dumps({'total_count':1,'jobs':[job]}).encode()
        result[ROOT+'jobs/'+str(jid)+'/logs']='\n'.join('2026-12-04T21:00:0%d.123Z %s'%(i+1,m) for i,m in enumerate(markers)).encode()
    for rid,jid,source,wf,name,steps in (*a.EXTRA,*a.CREDIT_EXTRA,*a.RUNTIME_EXTRA):
        run={'id':rid,'head_sha':source,'head_branch':a.RUNTIME_BRANCH if rid in {v[0] for v in a.RUNTIME_EXTRA} else a.CREDIT_BRANCH if rid in {v[0] for v in a.CREDIT_EXTRA} else BRANCH,'event':'push','run_attempt':1,
             'status':'completed','conclusion':'failure' if bad==rid else 'success','path':wf,
             'repository':{'full_name':REPO},'head_repository':{'full_name':REPO}}
        rows=[]; logs=[]
        for index,(step,markers) in enumerate(steps):
            minute=index+1
            rows.append({'name':step,'number':index+3,'status':'completed','conclusion':'success',
                         'started_at':f'2026-12-04T21:{minute:02}:00Z',
                         'completed_at':f'2026-12-04T21:{minute:02}:15Z'})
            logs.extend(f'2026-12-04T21:{minute:02}:{n+1:02}.123Z {m}' for n,m in enumerate(markers))
        job={'id':jid,'run_id':rid,'head_sha':source,'run_attempt':1,'name':name,
             'status':'completed','conclusion':'success','steps':rows}
        result[ROOT+'runs/'+str(rid)]=json.dumps(run).encode()
        key=ROOT+'runs/'+str(rid)+'/jobs?filter=all&per_page=100'
        jobs=json.loads(result[key])['jobs'] if key in result else []
        jobs.append(job)
        result[key]=json.dumps({'total_count':len(jobs),'jobs':jobs}).encode()
        result[ROOT+'jobs/'+str(jid)+'/logs']='\n'.join(logs).encode()
    return lambda path,cap,deadline:result[path]

def main():
    root=Path(__file__).resolve().parent.parent
    candidate=l.git(root,'rev-parse','HEAD').decode().strip()
    a.candidate(root,candidate)
    reject(lambda:a.candidate(root,a.SIXTH_BASE))
    reject(lambda:a.candidate(root,a.FIFTH_BASE))
    reject(lambda:a.candidate(root,a.PREVIOUS_SIXTH))
    reject(lambda:a.candidate(root,a.CREDIT_BASE))
    reject(lambda:a.candidate(root,a.FAILED_CREDIT_REVIEW))
    reject(lambda:a.candidate(root,a.QUALIFIED_CREDIT_REVIEW))
    # Preserve the previously qualified isolated controller and streaming
    # implementation byte-for-byte; only the compact generation constants
    # change the consumed-generation exclusion.
    assert (root/'tools/modal_isolated_prepare.py').read_bytes()==l.git(root,'show',a.CREDIT_BASE+':tools/modal_isolated_prepare.py')
    assert (root/'tools/modal_compact_layer.py').read_bytes()==l.git(root,'show',a.SIXTH_BASE+':tools/modal_compact_layer.py')
    assert (root/'tools/modal_offline_repo.py').read_bytes()==l.git(root,'show',a.RUNTIME_LFS+':tools/modal_offline_repo.py')
    for rejected in (a.TIMING_REVIEW,a.RUNTIME_DIAGNOSTIC,a.RUNTIME_GIT,a.RUNTIME_LFS_DIAGNOSTIC,a.RUNTIME_LFS,a.QUALIFIED_RUNTIME,a.PROMOTED):
        reject(lambda:a.candidate(root,rejected))
    # Bind the tested owning source into the existing sealed guest bundle.
    from modal_compact_execution import source_bundle,seals
    import hashlib
    bundle=source_bundle(root/'tools')
    assert bundle['modal_offline_repo.py']==l.git(root,'show',a.RUNTIME_LFS+':tools/modal_offline_repo.py')
    assert seals(bundle)['modal_offline_repo.py']==hashlib.sha256(bundle['modal_offline_repo.py']).hexdigest()
    reject(lambda:l.main(['--once']))
    reject(lambda:l.main(['--admission-check']))
    class NoProvider:
        def __getattr__(self,name):raise AssertionError('provider accessed before admission: '+name)
    reject(lambda:provider.CompactTransaction(NoProvider(),root,os.environ))
    reject(lambda:a.conditional_admission(root,os.environ))
    with tempfile.TemporaryDirectory(prefix='andarium-admission-fixture-') as td:
        p=Path(td);repo=p/'repo'
        subprocess.run(['git','clone','--quiet','--shared','--no-checkout',str(root),str(repo)],check=True,timeout=20)
        l.git(repo,'config','user.email','fixture@example.invalid')
        l.git(repo,'config','user.name','Local fixture')
        def checkout(ref):l.git(repo,'checkout','--quiet','--detach',ref)
        def commit(path,obj):
            (repo/path).write_text(obj if isinstance(obj,str) else json.dumps(obj))
            l.git(repo,'add','--',path)
            l.git(repo,'commit','--quiet','-m','Local only synthetic fixture')
            return l.git(repo,'rev-parse','HEAD').decode().strip()
        def dash():
            return {'workspace':'seanemcee','observed_utc':datetime.now(timezone.utc).isoformat(),
                    'storage_upper_bytes':146*GIB,'egress_upper_bytes':0,
                    'storage_allowance_bytes':1024*GIB,'egress_allowance_bytes':1024*GIB,
                    'included_compute_usd':30,'monthly_limit_usd':30,'out_of_pocket_limit_usd':0}
        d={'schema':1,'reviewed_candidate':candidate,'review_run_id':1111,'review_job_id':2222,
           'production_activation_approved':True,'exclusive_workspace':True,'egress_metric':EGRESS_METRIC}
        from test_modal_promotion_queue import queue_fixture
        spec=(1111,2222,candidate,a.QUEUE_WORKFLOW,a.QUEUE_STEP,a.QUEUE_MARKERS)
        specs=(*a.PRIOR,a.RUNTIME_REVIEW_SPEC,a.ORIGINAL_REVIEW)
        def all_evidence(specs,bad=None):
            historical=evidence(specs,bad=bad)
            q=queue_fixture(candidate,bad=bad)
            return lambda path,cap,end:q(path,cap,end) if path in q.paths else historical(path,cap,end)
        checkout(candidate)
        parent=commit(a.DECISION,d)
        plan=CompactCapacity(224*1024**2,146*GIB,0,0,0)
        def approval(parent,dashboard=None):
            return {'schema':1,'reviewed_source':parent,'generation':l.GEN,'volume_id':l.REVIEWED_VOLUME_ID,
                'authorized_vm_count':1,'max_seconds':1200,'max_credit_usd':2,'out_of_pocket_limit_usd':0,
                'capacity':vars(plan),'dashboard':dashboard if dashboard is not None else dash()}
        ep=p/'event.json'
        def setup(parent,doc,*,actor=a.OWNER,sender=a.OWNER):
            checkout(parent)
            current=commit(l.APPROVAL,doc)
            ep.write_text(json.dumps({'before':parent,'after':current,'ref':'refs/heads/'+l.BRANCH,
                    'forced':False,'deleted':False,'created':False,'sender':{'login':sender}}))
            env=os.environ.copy()|{'GITHUB_SHA':current,'GITHUB_EVENT_PATH':str(ep),'GITHUB_RUN_ID':'123456',
                    'GITHUB_ACTOR':actor,'GITHUB_TRIGGERING_ACTOR':actor,
                    'GITHUB_ACTIONS':'true','GITHUB_REPOSITORY':l.REPO,'GITHUB_REF':'refs/heads/'+l.BRANCH,
                    'GITHUB_EVENT_NAME':'push','GITHUB_RUN_ATTEMPT':'1'}
            row={'id':123456,'run_attempt':1,'head_sha':current,'head_branch':l.BRANCH,'event':'push',
                 'path':l.WORKFLOW,'status':'in_progress','repository':{'full_name':l.REPO},
                 'head_repository':{'full_name':l.REPO},'actor':{'login':a.OWNER},'triggering_actor':{'login':a.OWNER}}
            ref={'ref':'refs/heads/'+l.BRANCH,'object':{'sha':current,'type':'commit'}}
            def fetch(path):
                return {'total_count':1,'workflow_runs':[row]} if '/actions/' in path else ref
            return current,env,fetch,row,ref
        current,env,fetch,row,ref=setup(parent,approval(parent))
        def check(env=env,fetch=fetch,ev=None):
            return a.conditional_admission(repo,env,fetch=fetch,fetch_evidence=all_evidence(specs) if ev is None else ev)
        proof=check()
        assert a.recheck_admission(repo,env,proof,fresh=True,fetch=fetch)==proof
        reject(lambda:a.recheck_admission(repo,env,proof|{'run_id':'999'},fresh=True,fetch=fetch))
        # Exercise owning gate and constructor on real Git fixtures, with
        # inert authenticated GitHub responses. Invalid records must stop
        # even a provider whose every attribute would raise AssertionError.
        real_gate=a.conditional_admission
        with patch.object(a,'conditional_admission',side_effect=lambda r,e:real_gate(r,e,fetch=fetch,fetch_evidence=all_evidence(specs))):
            assert provider.require_runtime_qualification(repo,env)==proof
            reject(lambda:provider.CompactTransaction(NoProvider(),repo,env|{'GITHUB_ACTOR':'other'}))
        badtx=provider.CompactTransaction.__new__(provider.CompactTransaction)
        badtx.state='reviewed';badtx.modal=NoProvider()
        reject(badtx.claim)
        assert badtx.state=='failed'
        badtx.state='reviewed'
        reject(lambda:l.launch(badtx,repo,env))
        badtx.state='claimed'
        reject(lambda:badtx.bind_existing_writer('sb-fixture'))
        badtx.state='bound'
        reject(lambda:provider.execute_bound(badtx,l.PHASES))
        badtx.state='bound'
        reject(lambda:badtx.finish({}))
        assert proof['authorization_sha']==current and proof['decision_sha']==parent and proof['candidate_sha']==candidate
        for rid in (*[item[0] for item in a.PRIOR],*[item[0] for item in (*a.EXTRA,*a.CREDIT_EXTRA,*a.RUNTIME_EXTRA)],a.RUNTIME_REVIEW_SPEC[0],a.ORIGINAL_REVIEW[0],1111):
            reject(lambda:check(ev=all_evidence(specs,bad=rid)))
        # A successful two-job workflow must include both exact jobs, with
        # distinct job IDs and both original executable receipts.
        actual=all_evidence(specs)
        for rid in (47464040993,47465131591,47466422655,47466422679,47471440336,47472886525,47473297769,47473752738,47474025158,47484538560,47487648462,1111):
            key=ROOT+'runs/'+str(rid)
            wrong=json.loads(actual(key,1048576,0))|{'head_branch':BRANCH}
            reject(lambda:check(ev=lambda path,cap,end:json.dumps(wrong).encode() if path==key else actual(path,cap,end)))
        key=ROOT+'runs/47448446553/jobs?filter=all&per_page=100'
        good=json.loads(actual(key,1048576,0))
        assert good['total_count']==2
        for badjobs in ({'total_count':1,'jobs':good['jobs'][:1]},
                        {'total_count':2,'jobs':[good['jobs'][0]]*2}):
            reject(lambda badjobs=badjobs:check(ev=lambda path,cap,end:
                json.dumps(badjobs).encode() if path==key else actual(path,cap,end)))
        reject(lambda:check(env=env|{'GITHUB_ACTOR':'other'}))
        reject(lambda:check(env=env|{'GITHUB_TRIGGERING_ACTOR':'other'}))
        reject(lambda:check(fetch=lambda path:{'total_count':1,'workflow_runs':[row|{'actor':{'login':'other'}}]} if '/actions/' in path else ref))
        reject(lambda:check(fetch=lambda path:fetch(path) if '/actions/' in path else ref|{'object':{'sha':parent,'type':'commit'}}))
        (repo/'untracked-fixture').write_text('unexpected')
        reject(check)
        reject(lambda:a.recheck_admission(repo,env,proof,fresh=True,fetch=fetch))
        (repo/'untracked-fixture').unlink()
        current2,env2,fetch2,*_=setup(candidate,approval(candidate))
        reject(lambda:check(env=env2,fetch=fetch2))
        for change in ({'exclusive_workspace':False},{'production_activation_approved':False},
                       {'reviewed_candidate':'0'*40},{'egress_metric':'unreviewed'}):
            checkout(candidate)
            wrong=commit(a.DECISION,d|change)
            _,e,f,*_=setup(wrong,approval(wrong))
            reject(lambda:check(env=e,fetch=f))
        # Reproduce the old last-key-wins acceptance using actual sole-addition
        # Git fixtures, then require the exact new rejection reason.
        def reject_ambiguous(fn):
            try:fn()
            except ValueError as exc:
                assert str(exc).startswith('duplicate key in owner record: '),str(exc)
            else:raise AssertionError('ambiguous owner record accepted')
        checkout(candidate)
        ambiguous='{"exclusive_workspace":false,'+json.dumps(d)[1:]
        assert json.loads(ambiguous)==d
        wrong=commit(a.DECISION,ambiguous)
        _,e,f,*_=setup(wrong,approval(wrong))
        reject_ambiguous(lambda:check(env=e,fetch=f))
        doc=approval(parent)
        ambiguous=json.dumps(doc).replace('"outstanding_egress": 0','"outstanding_egress": 1073741824, "outstanding_egress": 0')
        assert ambiguous!=json.dumps(doc) and json.loads(ambiguous)==doc
        _,e,f,*_=setup(parent,ambiguous)
        reject_ambiguous(lambda:check(env=e,fetch=f))
        # Retry rejects the consumed generation, and preserves both original
        # owner records byte-for-byte even under a new authorization.
        from modal_compact_completion import FAILED_COMPACT_GENERATIONS
        for generation in FAILED_COMPACT_GENERATIONS:
            _,e,f,*_=setup(parent,approval(parent)|{'generation':generation})
            reject(lambda:check(env=e,fetch=f))
        for record in (*provider.FAILED_RECORDS,*provider.SECOND_FAILED_RECORDS,*provider.THIRD_FAILED_RECORDS,*provider.FOURTH_FAILED_RECORDS,*provider.FIFTH_FAILED_RECORDS):
            checkout(candidate)
            (repo/record).write_text('{}')
            l.git(repo,'add','--',record)
            l.git(repo,'commit','--quiet','-m','Local consumed record mutation')
            reject(lambda:provider.verify_consumed_source(repo,l.git(repo,'rev-parse','HEAD').decode().strip()))
        for change in ({'included_compute_usd':29},{'included_compute_usd':29.99},{'monthly_limit_usd':42.5},
                       {'monthly_limit_usd':29},{'out_of_pocket_limit_usd':1},
                       {'included_compute_usd':True},{'included_compute_usd':'42.50'}):
            _,e,f,*_=setup(parent,approval(parent,dash()|change))
            reject(lambda:check(env=e,fetch=f))
        for change in ({'max_seconds':1201},{'max_credit_usd':3},{'authorized_vm_count':2}):
            _,e,f,*_=setup(parent,approval(parent)|change)
            reject(lambda:check(env=e,fetch=f))
        stale=dash()|{'observed_utc':(datetime.now(timezone.utc)-timedelta(minutes=16)).isoformat()}
        _,e,f,*_=setup(parent,approval(parent,stale))
        reject(lambda:check(env=e,fetch=f))
        over=approval(parent)
        over['capacity']=dict(over['capacity'])|{'outstanding_egress':GIB}
        _,e,f,*_=setup(parent,over)
        reject(lambda:check(env=e,fetch=f))
    print(a.MARKERS[0],flush=True)
    print('RUNTIME_EXACT_GUEST_SOURCE_BINDING_PASS; NO_PROVIDER_ACCESS',flush=True)

if __name__=='__main__':main()
