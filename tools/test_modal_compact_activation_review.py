"""Targeted failure gates for source-only exact review evidence."""
import copy
import json
from time import monotonic
from modal_compact_activation_review import REVIEWS,REPO,BRANCH,ROOT,authenticate_review

def fixture(spec):
    rid,jid,source,wf,step,markers=spec
    run={'id':rid,'head_sha':source,'head_branch':BRANCH,'event':'push','run_attempt':1,
         'status':'completed','conclusion':'success','path':'.github/workflows/'+wf,
         'repository':{'full_name':REPO},'head_repository':{'full_name':REPO}}
    job={'id':jid,'run_id':rid,'head_sha':source,'run_attempt':1,'name':'review',
         'status':'completed','conclusion':'success','steps':[{'name':step,'number':3,
         'status':'completed','conclusion':'success','started_at':'2026-12-04T21:00:00Z',
         'completed_at':'2026-12-04T21:00:10Z'}]}
    logs='\n'.join('2026-12-04T21:00:0%d.123Z %s'%(i+1,m) for i,m in enumerate(markers))
    return run,{'total_count':1,'jobs':[job]},logs

def check(spec,mutate=None):
    rid,jid,*_=spec
    run,jobs,logs=fixture(spec)
    if mutate:run,jobs,logs=mutate(run,jobs,logs)
    def fetch(path,cap,deadline):
        data={ROOT+'runs/'+str(rid):json.dumps(run),
              ROOT+'runs/'+str(rid)+'/jobs?filter=all&per_page=100':json.dumps(jobs),
              ROOT+'jobs/'+str(jid)+'/logs':logs}[path]
        return data.encode()
    return authenticate_review(spec,monotonic()+5,fetch=fetch)

def setrun(k,v):
    return lambda r,j,l:({**r,k:v},j,l)
def setjob(k,v):
    def change(r,j,l):
        j['jobs'][0][k]=v
        return r,j,l
    return change

def reject(spec,mutate):
    try:check(spec,mutate)
    except (ValueError,KeyError,TypeError):return
    raise AssertionError('invalid review evidence accepted')

for spec in REVIEWS:
    assert check(spec)==spec[0]
    for k,v in [('run_attempt',2),('head_sha','0'*40),('conclusion','failure'),
                ('event','workflow_dispatch'),('path','unreviewed.yml')]:
        reject(spec,setrun(k,v))
    for k,v in [('id',1),('run_attempt',2),('conclusion','failure'),('steps',[])]:
        reject(spec,setjob(k,v))
    reject(spec,lambda r,j,l:(r,{**j,'total_count':2},l))
    reject(spec,lambda r,j,l:(r,j,l+'\n'+l))
    reject(spec,lambda r,j,l:(r,j,l.replace(spec[-1][0],spec[-1][0]+' ALTERED')))
    reject(spec,lambda r,j,l:(r,j,'unrelated output'))
    reject(spec,lambda r,j,l:(r,j,l.replace('21:00:0','21:01:0')))
print('COMPACT_ACTIVATION_REVIEW_EXACT_RUN_JOB_STEP_AND_FAILURE_GATES_PASS; NO_PROVIDER_ACCESS',flush=True)
