"""Actual Git source and route regression; no provider SDK or credentials."""
import json
from pathlib import Path
import os
import subprocess
import tempfile
from datetime import datetime,timezone,timedelta
from modal_promotion_queue import *
import modal_promotion_guard as g

def reject(fn):
    try:fn()
    except (ValueError,KeyError,TypeError,subprocess.CalledProcessError,TimeoutError):return
    raise AssertionError('unsafe queue behavior accepted')

def queue_fixture(source,bad=None):
    root='repos/'+REPO+'/actions/'
    rid=1111; rows=[]; data={}
    run={'id':rid,'head_sha':source,'head_branch':QUEUE_BRANCH,'event':'push','run_attempt':1,
         'status':'completed','conclusion':'failure' if bad==rid else 'success','path':DIR+WORKFLOW,
         'repository':{'full_name':REPO},'head_repository':{'full_name':REPO}}
    data[root+'runs/'+str(rid)]=json.dumps(run).encode()
    for i,(name,wf) in enumerate((*PROBES.items(),('review',None))):
        minute=i+1; jobid=2222 if name=='review' else 2300+i
        step=STEP if name=='review' else PROBE_STEP
        markers=MARKERS if name=='review' else (PROBE_MARKER+'='+wf,)
        rows.append({'name':name,'id':jobid,'run_id':rid,'head_sha':source,'run_attempt':1,
                     'status':'completed','conclusion':'success',
                     'started_at':f'2026-12-04T21:{minute:02}:00Z',
                     'completed_at':f'2026-12-04T21:{minute:02}:16Z',
                     'steps':[{'name':step,'number':3,
                     'status':'completed','conclusion':'success','started_at':f'2026-12-04T21:{minute:02}:00Z',
                     'completed_at':f'2026-12-04T21:{minute:02}:15Z'}]})
        data[root+'jobs/'+str(jobid)+'/logs']='\n'.join(f'2026-12-04T21:{minute:02}:{n+1:02}.123Z {m}' for n,m in enumerate(markers)).encode()
    data[root+'runs/'+str(rid)+'/jobs?filter=all&per_page=100']=json.dumps({'total_count':5,'jobs':rows}).encode()
    def fetch(path,cap,end):return data[path]
    fetch.paths=set(data)
    return fetch

def check_route(root,source,name):
    with tempfile.TemporaryDirectory(prefix='queue-route-') as td:
        ep=Path(td)/'event.json'
        env={'GITHUB_ACTIONS':'true','GITHUB_REPOSITORY':REPO,'GITHUB_REF':'refs/heads/'+BRANCH,
             'GITHUB_EVENT_NAME':'push','GITHUB_RUN_ATTEMPT':'1','GITHUB_EVENT_PATH':str(ep),
             'GITHUB_SHA':source,'GITHUB_JOB':JOBS[name][0]}
        event={'before':PROMOTED,'after':source,'ref':env['GITHUB_REF'],'forced':False,'deleted':False,'created':False}
        ep.write_text(json.dumps(event))
        lookup=lambda p:{'total_count':1,'workflow_runs':[{'id':1111}]}
        receipt=queue_fixture(source)
        def call(**kwargs):return g.route(root,env,name,fetch_json=kwargs.get('lookup',lookup),fetch_evidence=kwargs.get('evidence',receipt))
        assert call()=='promotion'
        reject(lambda:call(evidence=queue_fixture(source,bad=1111)))
        reject(lambda:call(lookup=lambda p:{'total_count':0,'workflow_runs':[]}))
        key='repos/'+REPO+'/actions/runs/1111/jobs?filter=all&per_page=100'
        inventory=json.loads(receipt(key,1048576,0))
        for bad in ({'total_count':4,'jobs':inventory['jobs'][:-1]},
                    {'total_count':5,'jobs':[inventory['jobs'][0]]*5}):
            reject(lambda bad=bad:call(evidence=lambda p,c,d:json.dumps(bad).encode() if p==key else receipt(p,c,d)))
        overlap=json.loads(receipt(key,1048576,0))
        # The step intervals and markers remain individually valid; only
        # the job lifetimes overlap, so the serialization invariant fails.
        overlap['jobs'][0]['completed_at']='2026-12-04T21:02:05Z'
        reject(lambda:call(evidence=lambda p,c,d:json.dumps(overlap).encode() if p==key else receipt(p,c,d)))
        ep.write_text(json.dumps(event|{'forced':True}))
        reject(call)
        ep.write_text(json.dumps(event|{'before':RUNTIME}))
        # Other pushes retain the historical route, never qualify as this successor.
        assert call()=='historical'

def main():
    import sys
    root=Path(__file__).resolve().parent.parent
    source=git(root,'rev-parse','HEAD').decode().strip()
    from modal_compact_conditional_admission import candidate as admit
    admit(root,source)
    reject(lambda:admit(root,PROMOTED))
    if len(sys.argv)==3 and sys.argv[1]=='--probe' and sys.argv[2] in PROBES:
        name=PROBES[sys.argv[2]]
        check_route(root,source,name)
        print(PROBE_MARKER+'='+name,flush=True)
        return
    if sys.argv[1:]:raise SystemExit('unknown queue verification command')
    # Original inventory remains unchanged; classify the actual second push
    # against all definitions without changing original classifier behavior.
    changed=git(root,'diff','--name-only','--no-renames',PROMOTED,source).decode().splitlines()
    paths=git(root,'ls-tree','-r','--name-only',source,'--',DIR).decode().splitlines()
    import re
    matches=set()
    for path in paths:
        filters=g.push_filters(git(root,'show',source+':'+path).decode())
        if filters and BRANCH in filters['branches'] and any(re.fullmatch(re.escape(pattern).replace(r'\*','[^/]*'),p) for pattern in filters['paths'] for p in changed):
            matches.add(path.removeprefix(DIR))
    assert len(paths)==97 and matches==set(QUEUE_FILES)|{'andarium-compact-conditional-admission-review.yml'}
    # All queue edits are exact additions. Allocation/acceptance workflow
    # bytes and every guest payload source remain unchanged by the delta.
    for name in ('andarium-compact-preparation-once.yml','andarium-compact-acceptance.yml'):
        assert git(root,'show',source+':'+DIR+name)==git(root,'show',PROMOTED+':'+DIR+name)
    with tempfile.TemporaryDirectory(prefix='queue-mutation-') as td:
        clone=Path(td)/'repo'
        subprocess.run(['git','clone','--quiet','--shared','--no-checkout',str(root),str(clone)],check=True,timeout=20)
        git(clone,'checkout','--quiet','--detach',source)
        git(clone,'config','user.name','Local test');git(clone,'config','user.email','test@example.invalid')
        path=DIR+QUEUE_FILES[0]
        p=clone/path;p.write_text(p.read_text().replace('queue: max','queue: single'))
        git(clone,'add',path);git(clone,'commit','--quiet','--amend','--no-edit')
        reject(lambda:admit(clone,git(clone,'rev-parse','HEAD').decode().strip()))
    print(MARKERS[0],flush=True)

if __name__=='__main__':main()
