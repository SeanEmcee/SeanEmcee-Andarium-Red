"""New adapter admission, guest mount setup, and shared preflight tests."""
from contextlib import ExitStack
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
from time import monotonic
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch

import modal_compact_provider as provider
import modal_compact_guest as guest
import modal_prepare_guest as original
from modal_compact_topology import CompactCapacity,qualify_views
from modal_checkpoint_transport import prefix
from modal_changed_layer import mounted,GIB
from modal_dependency_ingress import encode
from test_modal_compact_credit_budget import proof, RATE as CREDIT_RATE

GEN=provider.GEN
PLAN=CompactCapacity(8*1024**2,146*GIB,0,0,0)
RATE=Decimal('1.33603200')
ENV={'GITHUB_ACTIONS':'true','GITHUB_REPOSITORY':'SeanEmcee/SeanEmcee-Andarium-Red',
     'GITHUB_REF':'refs/heads/build/modal-android17-readiness','GITHUB_EVENT_NAME':'push','GITHUB_RUN_ATTEMPT':'1'}

def reject(fn,kind=ValueError):
    try: fn()
    except kind:return
    raise AssertionError('invalid transaction accepted')

def approval():
    with tempfile.TemporaryDirectory() as td:
        root=Path(td).resolve()
        def git(*args):
            return subprocess.check_output(['git','-C',str(root),*args],stderr=subprocess.DEVNULL).decode().strip()
        git('init','-q');git('config','user.name','Fixture');git('config','user.email','fixture@example.invalid')
        (root/'source.py').write_text('original\n')
        git('add','source.py');git('commit','-qm','reviewed source')
        parent=git('rev-parse','HEAD')
        reject(lambda:provider.reviewed_approval(root,ENV|{'GITHUB_SHA':parent}))
        path=root/provider.APPROVAL;path.parent.mkdir()
        # Synthetic dashboard only: exercise the real sixth-generation gate.
        dashboard={'workspace':'seanemcee','observed_utc':datetime.now(timezone.utc).isoformat(),
                   'storage_upper_bytes':PLAN.storage_used,'egress_upper_bytes':PLAN.egress_used,
                   'storage_allowance_bytes':1024*GIB,'egress_allowance_bytes':1024*GIB,
                   'included_compute_usd':30,'monthly_limit_usd':30,'out_of_pocket_limit_usd':0}
        doc={'schema':1,'reviewed_source':parent,'generation':GEN,'volume_id':'vo-fixture',
             'authorized_vm_count':1,'max_seconds':1200,'max_credit_usd':2,'out_of_pocket_limit_usd':0,
             'capacity':vars(PLAN),'dashboard':dashboard}
        def commit(value,extra=False):
            git('reset','--hard',parent)
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(encode(value));git('add',provider.APPROVAL)
            if extra:
                (root/'source.py').write_text('unreviewed\n');git('add','source.py')
            git('commit','-qm','fixture approval')
            return ENV|{'GITHUB_SHA':git('rev-parse','HEAD')}
        good=commit(doc)
        assert provider.reviewed_approval(root,good)==(doc,PLAN,good['GITHUB_SHA'])
        reject(lambda:provider.reviewed_approval(root,good|{'GITHUB_RUN_ATTEMPT':'2'}))
        for changes in ({'generation':'layer-raw'},{'authorized_vm_count':2},{'max_credit_usd':3},{'max_seconds':1201},
                        {'out_of_pocket_limit_usd':1},{'capacity':vars(PLAN)|{'egress_used':GIB}}):
            e=commit(doc|changes);reject(lambda:provider.reviewed_approval(root,e))
        # A higher spending limit alone never establishes eligible credits.
        for invalid in ({},dashboard|{'included_compute_usd':29},
                        dashboard|{'included_compute_usd':29.99},
                        dashboard|{'monthly_limit_usd':42.5,'included_compute_usd':42.5},
                        dashboard|{'out_of_pocket_limit_usd':1},
                        {k:v for k,v in dashboard.items() if k!='included_compute_usd'}):
            e=commit(doc|{'dashboard':invalid});reject(lambda:provider.reviewed_approval(root,e))
        e=commit(doc,True);reject(lambda:provider.reviewed_approval(root,e))
    print('COMPACT_AUTHORIZATION_ONLY_COMMIT_AND_ABSOLUTE_CAPS_PASS',flush=True)

def adapter():
    class Volume:
        def __init__(self,oid='vo-fixture'):
            self.object_id=oid
            self.rows={}
        def hydrate(self):pass
        def read_file(self,key):yield self.rows[key]
    vol=Volume()
    budget=provider.ControlBudget()
    reader=provider.ProviderReader(vol,GEN,PLAN,monotonic()+30,budget=budget)
    p=prefix(GEN)+'manifest.json'
    vol.rows[p]=b'abc'
    assert b''.join(reader.read(p))==b'abc'
    assert reader.payload_left==PLAN.remote_bytes-3
    reject(lambda:list(reader.read(prefix('layer-compact-other')+'manifest.json')))
    reader.payload_left=1
    reject(lambda:list(reader.read(p)))
    key=provider.control(GEN)+'attempt.json';vol.rows[key]=b'abcd'
    assert reader.read_control(key,8)==b'abcd' and budget.left==provider.CONTROL_RESERVE-8
    reject(lambda:reader.read_control(key,2))
    assert budget.left==provider.CONTROL_RESERVE-10
    rates={'cpu_hour_cost_sandbox':Decimal('0.141912'),'mem_gib_hour_cost_sandbox':Decimal('0.024012'),
           'egress_gib_cost':Decimal('0.04'),'volume_storage_gib_month_cost':Decimal('0.09')}
    assert provider.compute_reserve(rates)==RATE
    reject(lambda:provider.compute_reserve(rates|{'egress_gib_cost':Decimal('NaN')}))
    # Current unqualified runtime must fail before the marker, even when the
    # caller already holds an apparently reviewed transaction. SDK is inert.
    tx=provider.CompactTransaction.__new__(provider.CompactTransaction)
    tx.state='reviewed';tx.reconcile=Mock();tx.write_control=Mock()
    reject(tx.claim)
    tx.write_control.assert_not_called();tx.reconcile.assert_not_called()
    reject(tx.claim)
    # Exercise the future state transitions ONLY under a fixture override of
    # the runtime lock. No live SDK calls or actual provider mutation.
    tx.state='reviewed';tx.plan=PLAN;tx.source='d'*40;tx.duration=1600;tx.estimate=CREDIT_RATE
    tx.deadline=monotonic()+120;tx.volume=vol;tx.volume_id=vol.object_id
    from datetime import timedelta
    from modal_compact_completion import make_window
    now=datetime.now(timezone.utc)
    dash={'workspace':'seanemcee','observed_utc':now.isoformat(),'storage_upper_bytes':PLAN.storage_used,
          'egress_upper_bytes':PLAN.egress_used,'storage_allowance_bytes':1024*GIB,'egress_allowance_bytes':1024*GIB,
          'included_compute_usd':30,'monthly_limit_usd':30,'out_of_pocket_limit_usd':0}
    tx.evidence=make_window(dash,now,now+timedelta(seconds=1600))
    tx.credit_budget=proof(tx.evidence)
    tx.control_budget=provider.ControlBudget()
    tx.check_spending=Mock();tx.reconcile.reset_mock();tx.verify_activation=Mock()
    root=b'root receipt'
    tx.retained_read=lambda key,cap:root if key==provider.ROOT_PREFIX+'manifest.json' else encode({'image_id':provider.SNAPSHOT,'manifest_projects_verified_before_snapshot':1239})
    handle=NS(object_id='sb-fixture',poll=Mock(return_value=None))
    sdk=NS(Sandbox=NS(from_id=lambda value:handle,list=Mock(return_value=[handle])),
           Volume=NS(from_name=lambda *a,**k:vol))
    tx.modal=sdk
    with ExitStack() as stack:
        for k,v in {'require_runtime_qualification':Mock(),'verify_idle':Mock(),'pins':Mock(),
            'verify_receipts':Mock(),'verify_prior_attempts':Mock(),'verify_five_failed_attempts':Mock(),'absent':Mock(),
            'ROOT_SEAL':hashlib.sha256(root).hexdigest()}.items():
            stack.enter_context(patch.object(provider,k,v))
        with patch('modal_compact_launcher.validate_time',return_value=1100):
            raw=tx.claim()
        assert json.loads(raw)['encoded_cap']==PLAN.encoded_cap
        tx.write_control.assert_called_once()
        reject(tx.claim)
        tx.bind_existing_writer('sb-fixture')
        reject(lambda:tx.bind_existing_writer('sb-fixture'))
        assert not tx.terminated()
        handle.poll.return_value=137;sdk.Sandbox.list.return_value=[]
        assert tx.terminated()
        result={'identity':{},'manifest_sha256':'a'*64,'encoded_bytes':1}
        def finish(**kwargs):
            assert kwargs['terminated']()
            kwargs['reconcile']()
            return {'fixture':'pins'}
        with patch.object(provider,'complete',side_effect=finish):
            assert tx.finish(result)=={'fixture':'pins'}
        assert tx.state=='complete'
        reject(lambda:tx.finish(result))
        tx.state='bound';tx.reconcile.reset_mock()
        reject(lambda:tx.finish({}))
        assert tx.state=='failed'
        tx.reconcile.assert_called_once()
    # Exercise both consumed receipts, VMs, absence and USD19 reservation
    # separately from the synthetic state machine. No real provider.
    raw=b'failed immutable attempt fixture'
    terminal=NS(object_id=provider.FAILED_VM,poll=Mock(return_value=137))
    fake=NS(Sandbox=NS(from_id=Mock(return_value=terminal)))
    with patch.object(provider,'FAILED_ATTEMPT_SHA',hashlib.sha256(raw).hexdigest()),patch.object(provider,'absent') as missing:
        provider.verify_failed_attempt(fake,vol,lambda key,cap:raw)
        assert missing.call_count==2
        reject(lambda:provider.verify_failed_attempt(fake,vol,lambda key,cap:raw+b'altered'))
        terminal.poll.return_value=None
        reject(lambda:provider.verify_failed_attempt(fake,vol,lambda key,cap:raw))
        terminal.poll.return_value=137
        missing.side_effect=FileExistsError('unexpected successful result')
        reject(lambda:provider.verify_failed_attempt(fake,vol,lambda key,cap:raw),FileExistsError)
    second=b'second immutable failed attempt fixture'
    other=NS(object_id=provider.SECOND_FAILED_VM,poll=Mock(return_value=137))
    fake.Sandbox.from_id.side_effect=lambda value:{provider.FAILED_VM:terminal,provider.SECOND_FAILED_VM:other}[value]
    def read(key,cap):
        return second if key==provider.control(provider.RETRY_GEN)+'attempt.json' else raw
    with patch.object(provider,'FAILED_ATTEMPT_SHA',hashlib.sha256(raw).hexdigest()),patch.object(provider,'SECOND_FAILED_ATTEMPT_SHA',hashlib.sha256(second).hexdigest()),patch.object(provider,'absent') as missing:
        provider.verify_failed_attempts(fake,vol,read)
        assert missing.call_count==4
        reject(lambda:provider.verify_failed_attempts(fake,vol,lambda key,cap:raw))
        other.poll.return_value=None
        reject(lambda:provider.verify_failed_attempts(fake,vol,read))
        other.poll.return_value=137
        other.object_id='wrong'
        reject(lambda:provider.verify_failed_attempts(fake,vol,read))
        other.object_id=provider.SECOND_FAILED_VM
        missing.side_effect=[None,None,FileExistsError('unexpected second result')]
        reject(lambda:provider.verify_failed_attempts(fake,vol,read),FileExistsError)
    third=b'third immutable failed attempt fixture'
    last=NS(object_id=provider.THIRD_FAILED_VM,poll=Mock(return_value=137))
    fake.Sandbox.from_id.side_effect=lambda value:{
        provider.FAILED_VM:terminal,provider.SECOND_FAILED_VM:other,provider.THIRD_FAILED_VM:last}[value]
    def read_all(key,cap):
        if key==provider.control(provider.THIRD_GEN)+'attempt.json':return third
        return read(key,cap)
    with patch.object(provider,'FAILED_ATTEMPT_SHA',hashlib.sha256(raw).hexdigest()),patch.object(provider,'SECOND_FAILED_ATTEMPT_SHA',hashlib.sha256(second).hexdigest()),patch.object(provider,'THIRD_FAILED_ATTEMPT_SHA',hashlib.sha256(third).hexdigest()),patch.object(provider,'absent') as missing:
        provider.verify_all_failed_attempts(fake,vol,read_all)
        assert missing.call_count==6
        reject(lambda:provider.verify_all_failed_attempts(fake,vol,read))
        last.poll.return_value=None
        reject(lambda:provider.verify_all_failed_attempts(fake,vol,read_all))
        last.poll.return_value=137
        last.object_id='wrong'
        reject(lambda:provider.verify_all_failed_attempts(fake,vol,read_all))
        last.object_id=provider.THIRD_FAILED_VM
        missing.side_effect=[None,None,None,None,FileExistsError('unexpected third result')]
        reject(lambda:provider.verify_all_failed_attempts(fake,vol,read_all),FileExistsError)
    fourth=b'fourth immutable failed attempt fixture'
    fourth_vm=NS(object_id=provider.FOURTH_FAILED_VM,poll=Mock(return_value=137))
    fake.Sandbox.from_id.side_effect=lambda value:{
        provider.FAILED_VM:terminal,provider.SECOND_FAILED_VM:other,
        provider.THIRD_FAILED_VM:last,provider.FOURTH_FAILED_VM:fourth_vm}[value]
    def read_four(key,cap):
        if key==provider.control(provider.FOURTH_GEN)+'attempt.json':return fourth
        return read_all(key,cap)
    with patch.object(provider,'FAILED_ATTEMPT_SHA',hashlib.sha256(raw).hexdigest()),patch.object(provider,'SECOND_FAILED_ATTEMPT_SHA',hashlib.sha256(second).hexdigest()),patch.object(provider,'THIRD_FAILED_ATTEMPT_SHA',hashlib.sha256(third).hexdigest()),patch.object(provider,'FOURTH_FAILED_ATTEMPT_SHA',hashlib.sha256(fourth).hexdigest()),patch.object(provider,'absent') as missing:
        provider.verify_four_failed_attempts(fake,vol,read_four)
        assert missing.call_count==8
        reject(lambda:provider.verify_four_failed_attempts(fake,vol,read_all))
        fourth_vm.poll.return_value=None
        reject(lambda:provider.verify_four_failed_attempts(fake,vol,read_four))
        fourth_vm.poll.return_value=137
        fourth_vm.object_id='wrong'
        reject(lambda:provider.verify_four_failed_attempts(fake,vol,read_four))
        fourth_vm.object_id=provider.FOURTH_FAILED_VM
        missing.side_effect=[None]*6+[FileExistsError('unexpected fourth result')]
        reject(lambda:provider.verify_four_failed_attempts(fake,vol,read_four),FileExistsError)
    fifth=b'fifth immutable failed attempt fixture'
    fifth_vm=NS(object_id=provider.FIFTH_FAILED_VM,poll=Mock(return_value=137))
    fake.Sandbox.from_id.side_effect=lambda value:{
        provider.FAILED_VM:terminal,provider.SECOND_FAILED_VM:other,
        provider.THIRD_FAILED_VM:last,provider.FOURTH_FAILED_VM:fourth_vm,
        provider.FIFTH_FAILED_VM:fifth_vm}[value]
    def read_five(key,cap):
        if key==provider.control(provider.FIFTH_GEN)+'attempt.json':return fifth
        return read_four(key,cap)
    with patch.object(provider,'FAILED_ATTEMPT_SHA',hashlib.sha256(raw).hexdigest()),patch.object(provider,'SECOND_FAILED_ATTEMPT_SHA',hashlib.sha256(second).hexdigest()),patch.object(provider,'THIRD_FAILED_ATTEMPT_SHA',hashlib.sha256(third).hexdigest()),patch.object(provider,'FOURTH_FAILED_ATTEMPT_SHA',hashlib.sha256(fourth).hexdigest()),patch.object(provider,'FIFTH_FAILED_ATTEMPT_SHA',hashlib.sha256(fifth).hexdigest()),patch.object(provider,'absent') as missing:
        provider.verify_five_failed_attempts(fake,vol,read_five)
        assert missing.call_count==10
        reject(lambda:provider.verify_five_failed_attempts(fake,vol,read_four))
        fifth_vm.poll.return_value=None
        reject(lambda:provider.verify_five_failed_attempts(fake,vol,read_five))
        fifth_vm.poll.return_value=137
        fifth_vm.object_id='wrong'
        reject(lambda:provider.verify_five_failed_attempts(fake,vol,read_five))
        fifth_vm.object_id=provider.FIFTH_FAILED_VM
        missing.side_effect=[None]*8+[FileExistsError('unexpected fifth result')]
        reject(lambda:provider.verify_five_failed_attempts(fake,vol,read_five),FileExistsError)
    with patch.object(provider,'check_reservation',return_value=Decimal('14.50')):
        assert provider.check_compact_reservation(None,None,None)==Decimal('14.50')
    with patch.object(provider,'check_reservation',return_value=Decimal('14.50000001')):
        reject(lambda:provider.check_compact_reservation(None,None,None))
    assert provider.PRIOR_COMPACT_EXPOSURE+provider.COMPACT_ATTEMPT_CREDIT==28
    print('COMPACT_ADAPTER_SCOPE_SHARED_CAP_AND_SINGLE_USE_STATE_PASS; RUNTIME_LOCK_PRESERVED',flush=True)

def mount_setup():
    with tempfile.TemporaryDirectory() as td:
        root=Path(td).resolve();volume=root/'volume';volume.mkdir()
        local=root/'local';local.mkdir();views=root/'views';views.mkdir()
        writer=root/'writer';end=monotonic()+60
        def command(*args):
            subprocess.run(args,check=True,timeout=10,stdout=subprocess.DEVNULL)
        live=()
        try:
            command('mount','-t','tmpfs','-o','size=32m','tmpfs',str(volume))
            a=volume/'donor-a';b=volume/'donor-b';a.mkdir();b.mkdir()
            (a/'input').write_bytes(b'original')
            inputs=[(a,views/'a'),(b,views/'b')]
            live=guest.setup_views(volume,writer,GEN,inputs,end)
            assert len(qualify_views(volume,writer,GEN,inputs,[local,views/'a',views/'b']))==4
            assert (views/'a'/'input').read_bytes()==b'original'
            reject(lambda:(views/'a'/'input').write_bytes(b'changed'),OSError)
            (writer/'fixture').write_bytes(b'checkpoint')
            assert (volume/prefix(GEN)/'fixture').read_bytes()==b'checkpoint'
            reject(lambda:guest.setup_views(volume,root/'second',GEN,[(a,root/'new-a')],end),FileExistsError)
            assert (a/'input').read_bytes()==b'original'
        finally:
            for p in reversed(live):
                if mounted(p):command('umount',str(p))
            if mounted(volume):command('umount',str(volume))
    print('ACTUAL_SINGLE_ROOT_COMPACT_MOUNT_SETUP_PASS; LOCAL_LINUX_ONLY',flush=True)

def shared_preflight():
    with patch.object(original,'readonly_mount',return_value=(7,)),patch.object(original,'preflight_inputs') as shared:
        original.preflight(30)
        args=shared.call_args.args
        assert args[1:4]==(original.ROOT_INPUT,original.DEPS,original.RETAINED/original.MANIFEST)
        args[4]()
    assert guest.preflight_inputs is original.preflight_inputs
    # Actual provider root, original layer setup, and producer are not run.
    root=Path(guest.VOLUME_MOUNT)
    views=Path('/compact-fixture-views')
    a,b,c,gitdirs,inputs=guest.layout(root,views)
    assert len(inputs)==5
    assert set(gitdirs)=={'producer','Kernarium'}
    assert all(src.is_relative_to(root) for src,_ in inputs)
    print('SHARED_ORIGINAL_PREFLIGHT_AND_EXACT_DONOR_LAYOUT_PASS; DISPATCH_ONLY',flush=True)

if __name__=='__main__':
    approval();adapter();mount_setup();shared_preflight()
