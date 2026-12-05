"""Credential-free exact launcher regressions; all provider objects are local fixtures."""
from datetime import datetime,timedelta,timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
import tempfile
from time import monotonic
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch
from contextlib import ExitStack

import modal_compact_launcher as l
from modal_compact_completion import make_window
from modal_compact_topology import CompactCapacity,GIB
from test_modal_compact_credit_budget import proof, RATE as CREDIT_RATE

def reject(fn):
    try:fn()
    except (ValueError,TimeoutError):return
    raise AssertionError('unsafe launcher path accepted')

def dashboard():
    return {'workspace':'seanemcee','observed_utc':datetime.now(timezone.utc).isoformat(),
            'storage_upper_bytes':146*GIB,'egress_upper_bytes':0,
            'storage_allowance_bytes':1024*GIB,'egress_allowance_bytes':1024*GIB,
            'included_compute_usd':30,'monthly_limit_usd':30,'out_of_pocket_limit_usd':0}

def routes():
    root=Path(__file__).resolve().parent.parent
    actual=os.environ.copy()
    assert l.route(root,actual)=='review'
    reject(lambda:l.dispatch(root,actual))
    with tempfile.TemporaryDirectory(prefix='andarium-compact-local-route-') as td:
        temp=Path(td);repo=temp/'repo'
        subprocess.run(['git','clone','--quiet','--shared','--no-checkout',str(root),str(repo)],check=True,timeout=20)
        l.git(repo,'config','user.email','fixture@example.invalid')
        l.git(repo,'config','user.name','Local fixture')
        parent=actual['GITHUB_SHA']
        l.git(repo,'checkout','--quiet','--detach',parent)
        approval=repo/l.APPROVAL
        plan=CompactCapacity(224*1024**2,146*GIB,0,0,0)
        doc={'schema':1,'reviewed_source':parent,'generation':l.GEN,'volume_id':l.REVIEWED_VOLUME_ID,
             'authorized_vm_count':1,'max_seconds':1200,'max_credit_usd':2,'out_of_pocket_limit_usd':0,
             'capacity':vars(plan),'dashboard':dashboard()}
        approval.write_text(json.dumps(doc))
        l.git(repo,'add','--',l.APPROVAL)
        l.git(repo,'commit','--quiet','-m','Local only authorization routing fixture')
        sha=l.git(repo,'rev-parse','HEAD').decode().strip()
        ep=temp/'event.json'
        def event(**kw):
            ep.write_text(json.dumps({'before':parent,'after':sha,'ref':'refs/heads/'+l.BRANCH,
                                     'forced':False,'deleted':False,'created':False,'head_commit':{'id':sha}}|kw))
            return actual|{'GITHUB_SHA':sha,'GITHUB_EVENT_PATH':str(ep),'GITHUB_RUN_ID':'123456'}
        env=event()
        assert l.route(repo,env)=='prepare'
        row={'id':123456,'run_attempt':1,'head_sha':sha,'head_branch':l.BRANCH,'event':'push',
             'path':l.WORKFLOW,'status':'in_progress','repository':{'full_name':l.REPO},'head_repository':{'full_name':l.REPO}}
        ref={'ref':'refs/heads/'+l.BRANCH,'object':{'sha':sha,'type':'commit'}}
        def fetch(path):
            return {'total_count':1,'workflow_runs':[row]} if '/actions/' in path else ref
        assert l.dispatch(repo,env,fetch=fetch)==sha
        reject(lambda:l.dispatch(repo,env,fetch=lambda path:{'total_count':2,'workflow_runs':[row,row]}))
        reject(lambda:l.dispatch(repo,env,fetch=lambda path:{'total_count':1,'workflow_runs':[row|{'run_attempt':2}]}))
        reject(lambda:l.dispatch(repo,env,fetch=lambda path:fetch(path) if '/actions/' in path else ref|{'object':{'sha':parent,'type':'commit'}}))
        reject(lambda:l.route(repo,env|{'GITHUB_RUN_ATTEMPT':'2'}))
        reject(lambda:l.route(repo,event(forced=True)))
        reject(lambda:l.route(repo,event(before='a'*40)))
        env=event()
        approval.write_text('{}')
        reject(lambda:l.route(repo,env))
        l.git(repo,'checkout','--',l.APPROVAL)
        l.git(repo,'checkout','--quiet','--detach',parent)
        approval.write_text(json.dumps(doc))
        (repo/'local-fixture.txt').write_text('unrelated source')
        l.git(repo,'add','--',l.APPROVAL,'local-fixture.txt')
        l.git(repo,'commit','--quiet','-m','Mixed local fixture')
        sha=l.git(repo,'rev-parse','HEAD').decode().strip()
        reject(lambda:l.route(repo,event()))
    print('COMPACT_ACTUAL_PUSH_AND_LOCAL_SINGLE_USE_DISPATCH_PASS; NO_PROVIDER_ACCESS',flush=True)

class Volume:
    object_id=l.REVIEWED_VOLUME_ID
    name=l.VOLUME
    def hydrate(self):pass
    def with_mount_options(self,*,read_only,sub_path):
        assert read_only is False and sub_path=='/'
        return self

def fixture(mode):
    tx=l.CompactTransaction.__new__(l.CompactTransaction)
    tx.state='reviewed';tx.writer_id=None;tx.source='a'*40
    tx.source_root=Path('/fixture-only')
    tx.volume=Volume();tx.volume_id=l.REVIEWED_VOLUME_ID;tx.app=object()
    tx.plan=CompactCapacity(224*1024**2,146*GIB,0,0,0)
    dash=dashboard();now=datetime.fromisoformat(dash['observed_utc'])
    tx.evidence=make_window(dash,now,now+timedelta(seconds=1600))
    tx.duration=1600;tx.deadline=monotonic()+1590
    tx.initial=Decimal('1.95932453')
    tx.estimate=CREDIT_RATE
    tx.credit_budget=proof(tx.evidence)
    rates={'cpu_hour_cost_sandbox':Decimal('0.141912'),'mem_gib_hour_cost_sandbox':Decimal('0.024012'),
           'egress_gib_cost':Decimal('0.04'),'volume_storage_gib_month_cost':Decimal('0.09')}
    tx.workspace=NS(name='seanemcee',hydrate=Mock(),billing=NS(rates=Mock(return_value=rates)))
    tx.check_spending=Mock()
    tx.reconcile=Mock(side_effect=ValueError('final billing rejected') if mode=='billing' else None)
    events=[]
    active=[]
    sb=NS(object_id='sb-fixture',poll=Mock(return_value=None),terminate=Mock())
    def stop(wait):
        assert wait is True
        sb.poll.return_value=137;active.clear();events.append('terminate')
    sb.terminate.side_effect=stop
    def create(*args,**kwargs):
        events.append('create')
        assert args==('sleep','infinity')
        assert kwargs=={'app':tx.app,'image':image,'name':l.NAME,'cpu':(8,8),'memory':(65536,65536),
                        'runtime':'vm','timeout':kwargs['timeout'],'block_network':True,
                        'volumes':{l.VOLUME_MOUNT:tx.volume},'secrets':[]}
        assert 1020<=kwargs['timeout']<=1200 and kwargs['timeout']<tx.duration-l.PHASES.independent_seconds
        if mode=='create':raise ValueError('ambiguous provider create failure')
        if mode=='unknown':sb.object_id=None
        active.append(sb)
        return sb
    image=NS(object_id=l.ROOT_IMAGE);snapshot=NS(object_id=l.SNAPSHOT)
    tx.modal=NS(Environment=NS(objects=NS(list=lambda:[NS(name='main')])),
        Volume=NS(objects=NS(list=lambda **kw:[tx.volume]),from_name=lambda *a,**kw:tx.volume),
        Image=NS(from_id=lambda key:image if key==l.ROOT_IMAGE else snapshot),
        Sandbox=NS(list=lambda:list(active),create=Mock(side_effect=create)))
    def claim():
        events.append('claim')
        if mode=='claim':raise ValueError('immutable marker rejected')
        tx.state='claimed'
    def bind(sid):
        events.append('bind')
        if mode=='bind':raise ValueError('binding failed')
        tx.state='bound';tx.writer_id=sid
    tx.claim=Mock(side_effect=claim);tx.bind_existing_writer=Mock(side_effect=bind)
    tx.verify_activation=Mock()
    tx.terminated=Mock(side_effect=lambda:sb.poll() is not None and not active)
    pins={'source':tx.source,'generation':l.GEN,'attempt_sha256':'b'*64,'result_sha256':'c'*64}
    def execute(tx0,budget):
        assert tx0 is tx and budget is l.PHASES
        events.append('execute')
        if mode=='execute':raise ValueError('guest failed')
        sb.terminate(wait=True);tx.state='complete'
        return pins|({'generation':'wrong'} if mode=='pins' else {})
    dispatch=Mock(side_effect=[tx.source,'b'*40] if mode=='drift' else None,return_value=tx.source)
    if mode=='short':tx.deadline=monotonic()+1000
    if mode=='concurrent':active.append(NS(object_id='sb-other'))
    with ExitStack() as stack:
        for k,v in {'require_runtime_qualification':Mock(),'dispatch':dispatch,
                    'checked_sources':Mock(return_value=28),'verify_idle':Mock(),
                    'execute_bound':Mock(side_effect=execute)}.items():
            stack.enter_context(patch.object(l,k,v))
        if mode=='success':
            assert l.launch(tx,Path('/fixture'),{})==pins
            assert tx.state=='complete'
            assert events==['claim','create','bind','execute','terminate']
        else:
            reject(lambda:l.launch(tx,Path('/fixture'),{}))
            assert tx.state=='failed'
        assert tx.modal.Sandbox.create.call_count==(0 if mode in ('short','concurrent','claim','drift') else 1)
        assert tx.reconcile.call_count==1
        if mode in ('bind','execute'):sb.terminate.assert_called_once_with(wait=True)
        if mode in ('unknown','create','short','concurrent','claim','drift'):sb.terminate.assert_not_called()
        if mode in ('short','concurrent'):tx.claim.assert_not_called()

def authentication_order():
    import builtins
    import modal_compact_provider as provider
    real_import=builtins.__import__
    class StopBeforeProvider(Exception):pass
    root=Path('/fixture')
    events=[]
    def importer(name,*args,**kwargs):
        if name=='modal':
            events.append('sdk-import')
            raise StopBeforeProvider()
        return real_import(name,*args,**kwargs)
    def gate(*args):
        events.append('full-authentication')
        return {'authorization_sha':'a'*40}
    def approval(*args):
        events.append('approval-rebind')
        return {},None,'a'*40
    with patch.object(builtins,'__import__',side_effect=importer),patch.object(
            provider,'require_runtime_qualification',side_effect=ValueError('denied')) as auth:
        reject(lambda:provider.CompactTransaction(None,root,{}))
        reject(lambda:provider.CompactTransaction(object(),root,{}))
        assert auth.call_count==2 and not events
    with patch.object(builtins,'__import__',side_effect=importer),patch.object(
            provider,'require_runtime_qualification',side_effect=gate) as auth,patch.object(
            provider,'reviewed_approval',side_effect=approval):
        try:provider.CompactTransaction(None,root,{})
        except StopBeforeProvider:pass
        else:raise AssertionError('SDK import boundary not reached')
        auth.assert_called_once_with(root,{})
        assert events==['full-authentication','approval-rebind','sdk-import']
    events.clear()
    with patch.object(builtins,'__import__',side_effect=importer),patch.object(
            provider,'require_runtime_qualification',side_effect=gate),patch.object(
            provider,'reviewed_approval',return_value=({},None,'b'*40)):
        reject(lambda:provider.CompactTransaction(None,root,{}))
        assert events==['full-authentication']
    import signal
    with patch.object(l,'require_runtime_qualification',side_effect=AssertionError('duplicate launcher auth')),patch.object(
            l,'CompactTransaction',return_value=object()) as constructor,patch.object(
            l,'launch') as launch,patch.object(signal,'signal'):
        l.main(['--once'])
        constructor.assert_called_once_with(None,Path(l.__file__).resolve().parent.parent,os.environ)
        launch.assert_called_once_with(constructor.return_value,Path(l.__file__).resolve().parent.parent,os.environ)
    print('PRELAUNCH_SINGLE_PROCESS_AUTHENTICATION_PASS; NO_PROVIDER_ACCESS',flush=True)


def main():
    authentication_order()
    reject(lambda:l.main(['--once']))
    reject(lambda:l.launch(None,Path('/fixture'),{}))
    routes()
    for mode in ('success','short','concurrent','claim','drift','create','unknown','bind','execute','pins','billing'):
        fixture(mode)
    print('COMPACT_SINGLE_CREATE_CONFIG_PHASES_FAILURE_CLEANUP_AND_FINAL_RECONCILIATION_PASS; PRODUCTION_LOCK_PRESERVED',flush=True)
if __name__=='__main__':main()
