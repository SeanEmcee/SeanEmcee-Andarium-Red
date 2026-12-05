"""Real local Git acceptance-only commit and inert read-only provider."""
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from types import SimpleNamespace as NS
from pathlib import Path
from contextlib import ExitStack
from unittest.mock import Mock,patch
import hashlib,json,os,subprocess,sys,tempfile
import modal_compact_acceptance as a
import modal_compact_provider as provider
import modal_prepare_once as original
import modal_vm_qualification as qualify
import modal_existing_input_evidence as retained
from modal_writable_push_route import git
from modal_compact_completion import make_window,attempt_receipt
from modal_compact_layer import format_for_generation
from modal_checkpoint_transport import PINS
from modal_isolated_prepare import KERNEL_SHA
from modal_dependency_ingress import encode
from test_modal_compact_credit_budget import proof, RATE, GROSS, RATES, summary

def reject(fn):
    try:fn()
    except ValueError:return
    raise AssertionError('unsafe acceptance admitted')

def main():
    root=Path(__file__).resolve().parent.parent
    now=datetime.now(timezone.utc);admitted=now-timedelta(minutes=20)
    observed=now-timedelta(minutes=1);finished=now-timedelta(minutes=2)
    rate=RATE;initial=GROSS
    plan=a.CompactCapacity(224*a.MIB,146*a.GIB,0,0,0)
    dashboard={'workspace':'seanemcee','observed_utc':admitted.isoformat(),
        'storage_upper_bytes':plan.storage_used,'egress_upper_bytes':0,
        'storage_allowance_bytes':1024*a.GIB,'egress_allowance_bytes':1024*a.GIB,
        'included_compute_usd':30,'monthly_limit_usd':30,'out_of_pocket_limit_usd':0}
    with tempfile.TemporaryDirectory(prefix='andarium-accept-local-') as td:
        temp=Path(td);repo=temp/'repo'
        subprocess.run(['git','clone','--quiet','--shared','--no-checkout',str(root),str(repo)],check=True,timeout=20)
        git(repo,'config','user.email','fixture@example.invalid');git(repo,'config','user.name','Local fixture')
        reviewed=os.environ['GITHUB_SHA'];git(repo,'checkout','--quiet','--detach',reviewed)
        def commit(path,doc):
            (repo/path).write_bytes(encode(doc));git(repo,'add','--',path)
            git(repo,'commit','--quiet','-m','Local only fixture; no push')
            return git(repo,'rev-parse','HEAD').decode().strip()
        approval={'schema':1,'reviewed_source':reviewed,'generation':a.GEN,'volume_id':a.REVIEWED_VOLUME_ID,
            'authorized_vm_count':1,'max_seconds':1200,'max_credit_usd':2,'out_of_pocket_limit_usd':0,
            'capacity':vars(plan),'dashboard':dashboard}
        source=commit(a.APPROVAL,approval)
        manifest=b'local manifest seal fixture';seal=hashlib.sha256(manifest).hexdigest()
        ident=PINS|{'phase':'source-prepared','prepared_source_sha256':'a'*64,'kernel_sha256':KERNEL_SHA,'toolchain_sha256':'b'*64}
        window=make_window(dashboard,admitted,admitted+timedelta(seconds=1500))
        credit=proof(window)
        attempt=attempt_receipt(source,a.GEN,8*a.GIB,plan,1500,rate,credit_budget=credit)
        result=encode({'generation':a.GEN,'identity':ident,'manifest_sha256':seal,'verified_bytes':8*a.GIB,
            'source_restore_verified':False,'format':format_for_generation(a.GEN),'encoded_cap':plan.encoded_cap,'encoded_bytes':123456})
        pins={'source':source,'generation':a.GEN,'attempt_sha256':hashlib.sha256(attempt).hexdigest(),'result_sha256':hashlib.sha256(result).hexdigest()}
        evidence={k:v for k,v in pins.items() if k!='generation'}|{'attempt':attempt,'result':result}
        scope={'source':source,'generation':a.GEN,'volume_id':a.REVIEWED_VOLUME_ID,'writer_id':'sb-fixture','capacity':vars(plan),
            'window':window,'credit_budget':credit,'provider_timeout_seconds':1200,
            'writer_started_utc':admitted.isoformat(),'writer_expires_utc':(admitted+timedelta(seconds=1200)).isoformat(),
            'initial_meter_usd':str(initial),'compute_reserve_usd':str(rate),'completed_utc':finished.isoformat()}
        final={'schema':1,'preparation_run_id':101,'pins':pins,'volume_id':a.REVIEWED_VOLUME_ID,'egress_metric':a.EGRESS_METRIC,
            'dashboard':dashboard|{'observed_utc':observed.isoformat(),'storage_upper_bytes':146*a.GIB+128*a.MIB},
            'outstanding_storage':0,'outstanding_egress':0,'exclusive_workspace':True}
        sha=commit(a.ATTESTATION,final)
        event=temp/'event.json'
        event.write_text(json.dumps({'before':source,'after':sha,'ref':'refs/heads/'+a.BRANCH,'forced':False,'deleted':False,'created':False}))
        env=os.environ.copy()|{'GITHUB_SHA':sha,'GITHUB_EVENT_PATH':str(event)}
        volume=NS(object_id=a.REVIEWED_VOLUME_ID,hydrate=Mock())
        sb=NS(object_id='sb-fixture',poll=Mock(return_value=137))
        workspace=NS(name='seanemcee',hydrate=Mock(),billing=NS(rates=Mock(return_value=RATES),summary=Mock(return_value=summary())))
        modal=NS(Workspace=NS(from_context=Mock(return_value=workspace)),
            Volume=NS(from_name=Mock(return_value=volume),objects=NS(list=Mock(return_value=[NS(name=qualify.VOLUME)]))),
            Environment=NS(objects=NS(list=Mock(return_value=[NS(name='main')]))),
            Sandbox=NS(from_id=Mock(return_value=sb),list=Mock(return_value=[])))
        resultkey=a.control(a.GEN)+'result.json';manifestkey=a.prefix(a.GEN)+'manifest.json'
        keys={resultkey:result,manifestkey:manifest}
        def read(vol,key,cap):
            assert vol is volume and key in keys and len(keys[key])<=cap
            return keys[key]
        with ExitStack() as stack:
            stack.enter_context(patch.dict(sys.modules,{'modal':modal}))
            stack.enter_context(patch('importlib.metadata.version',return_value='1.6.4'))
            stack.enter_context(patch.object(qualify,'inspect_provider'))
            stack.enter_context(patch.object(original,'verify_idle'))
            spending=stack.enter_context(patch.object(a,'recheck_credit',wraps=a.recheck_credit))
            failed=stack.enter_context(patch.object(provider,'verify_five_failed_attempts'))
            prep=stack.enter_context(patch.object(a,'preparation',return_value=(evidence,scope,plan,finished)))
            reader=stack.enter_context(patch.object(retained,'read_bounded',side_effect=read))
            emit=stack.enter_context(patch('builtins.print'))
            a.inspect_acceptance(repo,env)
            assert [c.args[1:] for c in reader.call_args_list]==[(resultkey,8192),(manifestkey,65536)]
            spending.assert_called_once_with(credit,workspace.billing.summary.return_value,RATES,window['sha256'])
            assert failed.call_count==1
            assert prep.call_args.args[:5]==(101,source,ident,seal,8*a.GIB)
            got=json.loads(emit.call_args.args[0].split('=',1)[1])
            assert got['acceptance_source']==sha and got['preparation_pins']==pins
            emit.reset_mock()
            sb.poll.return_value=None;reject(lambda:a.inspect_acceptance(repo,env));sb.poll.return_value=137
            keys[manifestkey]=manifest+b'x';reject(lambda:a.inspect_acceptance(repo,env));keys[manifestkey]=manifest
            spending.side_effect=ValueError('fixture billing rejection');reject(lambda:a.inspect_acceptance(repo,env));spending.side_effect=None
            modal.Sandbox.list.return_value=[NS(object_id='sb-other')];reject(lambda:a.inspect_acceptance(repo,env));modal.Sandbox.list.return_value=[]
            (repo/a.ATTESTATION).write_bytes(b'{}');reject(lambda:a.inspect_acceptance(repo,env))
            emit.assert_not_called()
    print('COMPACT_READONLY_ACCEPTANCE_ADAPTER_AND_FAILURE_GATES_PASS; NO_PROVIDER_ACCESS',flush=True)

if __name__=='__main__':main()
