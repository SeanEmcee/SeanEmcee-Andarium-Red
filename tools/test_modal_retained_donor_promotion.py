"""Exact promotion and bounded inspection fixture; no provider calls."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
from time import monotonic
from types import SimpleNamespace as N
from unittest.mock import patch
from datetime import datetime,timezone,timedelta
from decimal import Decimal
from modal_retained_donor_promotion import *
import modal_retained_donor_inspection as i
from modal_promotion_guard import route
from test_modal_retained_git_donor import reject,oid

def localgit(root,*args):
    return subprocess.check_output(['git','-C',str(root),*args],timeout=20).strip().decode()

def routing(root,source):
    triggers(root,source)
    with tempfile.TemporaryDirectory() as td:
        event=Path(td)/'push.json'
        event.write_text(json.dumps({'before':CONSUMED_SIXTH,'after':source,'ref':'refs/heads/'+BRANCH,'forced':False,'deleted':False,'created':False}))
        env={'GITHUB_ACTIONS':'true','GITHUB_REPOSITORY':REPO,'GITHUB_REF':'refs/heads/'+BRANCH,'GITHUB_EVENT_NAME':'push','GITHUB_RUN_ATTEMPT':'1','GITHUB_SHA':source,'GITHUB_EVENT_PATH':str(event)}
        with patch('modal_retained_donor_promotion.authenticate_candidate') as auth:
            for job in ('review','promisor'):
                assert route(root,env|{'GITHUB_JOB':job},LARGE)=='promotion'
            assert auth.call_count==2
            auth.side_effect=ValueError('unqualified')
            reject(lambda:route(root,env|{'GITHUB_JOB':'review'},LARGE))
        reject(lambda:route(root,env|{'GITHUB_JOB':'prepare'},LARGE))
        reject(lambda:route(root,env|{'GITHUB_JOB':'review','GITHUB_RUN_ATTEMPT':'2'},LARGE))
        event.write_text(json.dumps({'before':CONSUMED_SIXTH,'after':source,'ref':'refs/heads/'+BRANCH,'forced':True,'deleted':False,'created':False}))
        reject(lambda:route(root,env|{'GITHUB_JOB':'review'},LARGE))
    reject(lambda:candidate(root,OLD[1][2]))
    # exact current-run evidence, using synthetic metadata, never provider.
    rid,jid=101,202
    meta={'id':rid,'head_sha':source,'head_branch':REVIEW_BRANCH,'event':'push','run_attempt':1,'status':'completed','conclusion':'success','path':DIR+WORKFLOW,'repository':{'full_name':REPO},'head_repository':{'full_name':REPO}}
    job={'id':jid,'run_id':rid,'head_sha':source,'run_attempt':1,'name':'review','status':'completed','conclusion':'success','steps':[{'name':STEP,'status':'completed','conclusion':'success','started_at':'2026-12-05T08:00:00Z','completed_at':'2026-12-05T08:00:10Z'}]}
    logs='\n'.join('2026-12-05T08:00:0'+str(n+1)+'Z '+m for n,m in enumerate(MARKERS)).encode()
    def fetch(path,cap,deadline):
        if path==ROOT+'runs/101':return json.dumps(meta).encode()
        if path==ROOT+'runs/101/jobs?filter=all&per_page=100':return json.dumps({'total_count':1,'jobs':[job]}).encode()
        if path==ROOT+'jobs/202/logs':return logs
        raise AssertionError(path)
    def discover(path):
        assert path==ROOT+'workflows/'+WORKFLOW+'/runs?event=push&head_sha='+source+'&per_page=100'
        return {'total_count':1,'workflow_runs':[{'id':rid}]}
    assert authenticate_candidate(source,monotonic()+10,fetch_json=discover,fetch_evidence=fetch)==rid
    meta['run_attempt']=2
    reject(lambda:authenticate_candidate(source,monotonic()+10,fetch_json=discover,fetch_evidence=fetch))
    print(MARKERS[0],flush=True)

class Volume:
    def __init__(self,path,data):
        self.path=path;self.data=data;self.reads=[];self.kind='FILE';self.size=len(data);self.extra=False
    def iterdir(self,path,recursive=False):
        assert not recursive
        prefix=path.strip('/')+'/' if path!='/' else ''
        if self.path.startswith(prefix):
            child=prefix+self.path[len(prefix):].split('/')[0]
            if child==self.path:
                yield N(path=child,type=N(name=self.kind),size=self.size)
                if self.extra:yield N(path=child,type=N(name=self.kind),size=self.size)
            else:yield N(path=child,type=N(name='DIRECTORY'),size=0)
    def read_file(self,path):
        assert path==self.path;self.reads.append(path);yield self.data

def inspection():
    with tempfile.TemporaryDirectory() as td:
        local=Path(td).resolve()
        localgit(local,'init','--object-format=sha1','-q')
        raw=b'exact donor fixture\n';(local/'bin').mkdir();(local/'bin/tool').write_bytes(raw)
        localgit(local,'add','.');localgit(local,'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','fixture')
        rev=localgit(local,'rev-parse','HEAD');target=oid(raw)
        path='aosp17/'+i.PROJECT+'/bin/tool'
        vol=Volume(path,raw)
        result=i.probe(i.Reader(vol,monotonic()+10),local,rev,target)
        assert result['oid']==target and result['bytes']==len(raw) and vol.reads==[path]
        for kind,size,extra in [('SYMLINK',len(raw),False),('FILE',i.PAYLOAD_CAP+1,False),('FILE',len(raw),True)]:
            v=Volume(path,raw);v.kind=kind;v.size=size;v.extra=extra
            reject(lambda:i.probe(i.Reader(v,monotonic()+10),local,rev,target));assert not v.reads
        v=Volume(path,b'corrupt')
        reject(lambda:i.probe(i.Reader(v,monotonic()+10),local,rev,target))
        v=Volume(path,raw);v.size=len(raw)-1
        reject(lambda:i.probe(i.Reader(v,monotonic()+10),local,rev,target))
        reject(lambda:i.Reader(vol,monotonic()-1).read(path,100),TimeoutError)
        reject(lambda:i.inspect(None,local,{},authorized=False,exclusive=False))
        now=datetime.now(timezone.utc)
        dash={'workspace':'seanemcee','observed_utc':now.isoformat(),'storage_upper_bytes':146*i.GIB,'egress_upper_bytes':0,'storage_allowance_bytes':1024*i.GIB,'egress_allowance_bytes':1024*i.GIB,'included_compute_usd':30,'monthly_limit_usd':30,'out_of_pocket_limit_usd':0}
        i.gate(dash,now)
        reject(lambda:i.gate(dash,now+timedelta(minutes=6)))
        reject(lambda:i.gate(dash|{'egress_upper_bytes':i.GIB-i.RESERVATION},now))
        # Even fresh dashboard evidence and explicit authority cannot
        # bypass the independently required transport proof.
        reject(lambda:i.inspect(None,local,dash,authorized=True,exclusive=True),fragment='hard transfer and deadline')
    print(MARKERS[1],flush=True)
if __name__=='__main__':
    root=Path(__file__).resolve().parent.parent
    routing(root,localgit(root,'rev-parse','HEAD'));inspection()
