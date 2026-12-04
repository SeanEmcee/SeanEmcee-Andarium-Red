"""Distinct single-use preparation authorization and prior receipt tests."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
from unittest.mock import patch

import modal_next_preparation_admission as a
import modal_prepare_once as controller
from modal_dependency_ingress import encode

BASE='fca13de00f87e3f6832b7af05c5bd2a30c7cb0d2'
ENV={'GITHUB_ACTIONS':'true','GITHUB_REPOSITORY':'SeanEmcee/SeanEmcee-Andarium-Red',
     'GITHUB_REF':'refs/heads/build/modal-android17-readiness','GITHUB_EVENT_NAME':'push',
     'GITHUB_RUN_ATTEMPT':'1'}

def reject(fn,kind=ValueError):
    try: fn()
    except kind: return
    raise AssertionError('unsafe admission accepted')

def authorization():
    with tempfile.TemporaryDirectory() as td:
        root=Path(td).resolve()
        def git(*args):
            return subprocess.check_output(['git','-C',str(root),*args],stderr=subprocess.DEVNULL).decode().strip()
        git('init','-q')
        git('config','user.name','Fixture')
        git('config','user.email','fixture@example.invalid')
        (root/'source.py').write_text('original\n')
        git('add','source.py');git('commit','-qm','reviewed source')
        parent=git('rev-parse','HEAD')
        env=ENV|{'GITHUB_SHA':parent}
        reject(lambda:a.load_authorization(root,env))
        p=root/a.APPROVAL;p.parent.mkdir()
        dashboard={'storage_upper_bytes':150*a.GIB,'egress_upper_bytes':a.GIB}
        doc={'schema':1,'generation':a.GEN,'reviewed_source':parent,'authorized_vm_count':1,
             'max_seconds':1800,'max_credit_usd':3,'out_of_pocket_limit_usd':0,'dashboard':dashboard}
        def commit(obj,extra=False):
            git('reset','--hard',parent)
            p.parent.mkdir(exist_ok=True)
            p.write_bytes(encode(obj))
            git('add',a.APPROVAL)
            if extra:
                (root/'source.py').write_text('unreviewed change\n');git('add','source.py')
            git('commit','-qm','fixture approval')
            return ENV|{'GITHUB_SHA':git('rev-parse','HEAD')}
        good=commit(doc)
        assert a.load_authorization(root,good)==dashboard
        reject(lambda:a.load_authorization(root,good|{'GITHUB_RUN_ATTEMPT':'2'}))
        reject(lambda:a.load_authorization(root,good|{'GITHUB_SHA':parent}))
        p.write_bytes(encode(doc|{'max_seconds':900}))
        reject(lambda:a.load_authorization(root,good))
        for change in ({'generation':'layer-20261204-preparation-corrected-once'},
                       {'reviewed_source':'e'*40},{'authorized_vm_count':2},
                       {'authorized_vm_count':True},{'max_credit_usd':4},
                       {'out_of_pocket_limit_usd':1},{'max_seconds':1801},
                       {'dashboard':dashboard|{'storage_upper_bytes':150*a.GIB+1}},
                       {'dashboard':dashboard|{'egress_upper_bytes':a.GIB+1}}):
            e=commit(doc|change)
            reject(lambda:a.load_authorization(root,e))
        mixed=commit(doc,extra=True)
        reject(lambda:a.load_authorization(root,mixed))
    print('DISTINCT_AUTHORIZATION_GIT_TRANSACTION_PASS exact_parent only_added_approval stale_or_mixed_rejected capacity_bounds',flush=True)

def prior():
    receipts={}
    statuses={}
    for key,source,vm in a.PRIOR:
        receipts['andarium-qualification/'+key+'/attempt.json']=encode({
            'source':source,'snapshot':a.SNAPSHOT,'root':a.ROOT_IMAGE,'timeout':1200,
            'max_credit_usd':'3','layer_bytes':8*a.GIB,'generation':'layer-'+key,
            'compute_ceiling_usd':'1.33603200'})
        statuses[vm]=137
    keys=list(receipts)
    vms=list(statuses)
    reads=[];polls=[]
    def read(key,cap):
        reads.append(key);assert cap==4096;return receipts[key]
    def poll(vm):
        polls.append(vm);return statuses[vm]
    assert a.verify_prior_attempts(read,poll) is True
    assert reads==keys and polls==vms
    for vm in vms:
        for bad in (None,0,True,143):
            reject(lambda:a.verify_prior_attempts(read,lambda v:bad if v==vm else 137))
    for key in keys:
        original=json.loads(receipts[key])
        for delta in ({'source':'e'*40},{'snapshot':'wrong'},{'root':'wrong'},
                      {'generation':a.GEN},{'max_credit_usd':'4'},{'layer_bytes':1},
                      {'timeout':1801},{'compute_ceiling_usd':'NaN'}):
            reject(lambda:a.verify_prior_attempts(lambda k,c:encode(original|delta)
                  if k==key else receipts[k],poll))
    print('BOTH_PRIOR_TERMINATION_RECEIPT_GATE_PASS; FIXTURES_ONLY',flush=True)

def locked():
    root=Path(controller.__file__).resolve().parent.parent
    assert not (root/a.APPROVAL).exists()
    with patch.dict(os.environ,ENV|{'GITHUB_SHA':'d'*40},clear=True):
        reject(controller.run)
    p=subprocess.run(['python3','-B',str(Path(controller.__file__)),'--once'],
                     stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=10)
    assert p.returncode!=0 and b'old approvals consumed' in p.stderr
    wf=(root/'.github/workflows/andarium-modal-preparation-once.yml').read_text()
    assert "paths: ['"+a.APPROVAL+"']" in wf
    assert 'tools/modal_prepare_once.py --next-once' in wf
    assert 'docs/modal-preparation-owner-evidence.json' not in wf
    assert a.GEN=='layer-'+a.NEXT_KEY and a.CONTROL=='andarium-qualification/'+a.NEXT_KEY+'/'
    assert all(a.NEXT_KEY!=key for key,_,_ in a.PRIOR)
    print('NEXT_LAUNCH_LOCKED_NO_APPROVAL_NO_PROVIDER_ACCESS; LEGACY_ENTRY_REJECTED',flush=True)

if __name__=='__main__':
    authorization();prior();locked()
