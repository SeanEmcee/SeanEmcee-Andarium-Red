"""Actual Git trigger classification and exact route rejection. No provider."""
from collections import Counter
import json
import os
from pathlib import Path
import tempfile
import subprocess
from modal_promotion_guard import *
from test_modal_compact_conditional_admission import evidence, reject
import modal_compact_conditional_admission as admission

def main():
    root=Path(__file__).resolve().parent.parent
    source=git(root,'rev-parse','HEAD').decode().strip()
    admission.candidate(root,source)
    reject(lambda:admission.candidate(root,RUNTIME))
    for rev,count in ((RUNTIME,95),(source,96)):
        rows=classify(root,rev)
        assert len(rows)==count and {n for n,status in rows.items() if status=='matches'}==set(JOBS)
        print('PROMOTION_TRIGGER_COUNTS='+json.dumps(dict(Counter(rows.values())),sort_keys=True),flush=True)
        for name,status in sorted(rows.items()):
            print('PROMOTION_TRIGGER '+rev[:12]+' '+name+' '+status,flush=True)
        assert sum(v=='matches' for v in rows.values())==11
    with tempfile.TemporaryDirectory(prefix='promotion-route-') as td:
        eventpath=Path(td)/'event.json'
        env={'GITHUB_ACTIONS':'true','GITHUB_REPOSITORY':REPO,'GITHUB_REF':'refs/heads/'+BRANCH,
             'GITHUB_EVENT_NAME':'push','GITHUB_RUN_ATTEMPT':'1','GITHUB_EVENT_PATH':str(eventpath),
             'GITHUB_SHA':source}
        event={'before':BASE,'after':source,'ref':env['GITHUB_REF'],'forced':False,'deleted':False,'created':False}
        def put(**changes):eventpath.write_text(json.dumps(event|changes))
        put()
        spec=review_spec(1111,2222,source)
        receipts=evidence((spec,))
        lookup=lambda p:{'total_count':1,'workflow_runs':[{'id':1111}]}
        for name,jobs in JOBS.items():
            for job in jobs:
                actual=env|{'GITHUB_JOB':job}
                assert route(root,actual,name,fetch_json=lookup,fetch_evidence=receipts)=='promotion'
        name=next(iter(JOBS));actual=env|{'GITHUB_JOB':JOBS[name][0]}
        def call(**kw):return route(root,actual,name,fetch_json=kw.get('fetch_json',lookup),fetch_evidence=kw.get('fetch_evidence',receipts))
        for changes in ({'forced':True},{'deleted':True},{'created':True},{'after':'0'*40},{'before':'0'*40},{'ref':'refs/heads/other'}):
            put(**changes);reject(call)
        put()
        reject(lambda:call(fetch_json=lambda p:{'total_count':0,'workflow_runs':[]}))
        reject(lambda:call(fetch_evidence=evidence((spec,),bad=1111)))
        reject(lambda:route(root,actual|{'GITHUB_RUN_ATTEMPT':'2'},name,fetch_json=lookup,fetch_evidence=receipts))
        reject(lambda:route(root,actual|{'GITHUB_JOB':'other'},name,fetch_json=lookup,fetch_evidence=receipts))
        put(before=RUNTIME)
        def forbidden(*a):raise AssertionError('historical route queried new evidence')
        assert route(root,actual,name,fetch_json=forbidden,fetch_evidence=forbidden)=='historical'
        # Real Git mutation: exact successor with same path inventory but
        # altered historical job body must be rejected.
        clone=Path(td)/'repo'
        subprocess.run(['git','clone','--quiet','--shared','--no-checkout',str(root),str(clone)],check=True,timeout=20)
        git(clone,'checkout','--quiet','--detach',source)
        git(clone,'config','user.name','Local test');git(clone,'config','user.email','test@example.invalid')
        modified=clone/(DIR+name)
        modified.write_text(modified.read_text().replace("timeout 50s","timeout 51s",1))
        git(clone,'add',DIR+name);git(clone,'commit','--quiet','--amend','--no-edit')
        bad=git(clone,'rev-parse','HEAD').decode().strip()
        reject(lambda:admission.candidate(clone,bad))
    print(MARKER,flush=True)

if __name__=='__main__':main()
