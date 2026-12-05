"""Source-only pre-allocation admission regressions. No provider access."""
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch
import hashlib
import modal_compact_provider as p
from modal_authenticated_recovery import READONLY_VM,WRITABLE_VM
from modal_writable_runtime_retry import FAILED_VM,FAILED_GEN,CONSUMED_GEN
from modal_checkpoint_transport import PINS,encode,prefix
from modal_prepare_once import authorized_duration
from modal_changed_layer import GIB
from modal_compact_completion import make_window, window_dashboard, admit, EGRESS_METRIC
from modal_compact_topology import CompactCapacity
from modal_dependency_ingress import owner_gate
from time import monotonic
from dataclasses import replace

def reject(fn):
    try:fn()
    except ValueError:return
    raise AssertionError('unsafe preparation admission accepted')

def main():
    now=datetime(2026,12,4,21,16,0,tzinfo=timezone.utc)
    fresh={'workspace':'seanemcee','observed_utc':now.isoformat(),
           'storage_upper_bytes':146*GIB,'egress_upper_bytes':0,
           'storage_allowance_bytes':1024*GIB,'egress_allowance_bytes':1024*GIB,
           'included_compute_usd':30,'monthly_limit_usd':30,'out_of_pocket_limit_usd':0}
    old=authorized_duration(fresh,now)
    assert old>900 and p.check_preparation_window(fresh,old,now)==old
    assert p.check_preparation_window(fresh,900,now+timedelta(seconds=1))==900
    reject(lambda:p.check_preparation_window(fresh,899,now))
    reject(lambda:p.check_preparation_window(fresh,1800,now+timedelta(seconds=1)))
    reject(lambda:p.check_preparation_window(fresh,900,now+timedelta(minutes=15,seconds=1)))
    reject(lambda:p.check_preparation_window(fresh|{'observed_utc':(now+timedelta(seconds=1)).isoformat()},900,now))
    expires=now+timedelta(minutes=29)
    window=make_window(fresh,now,expires)
    assert window['egress_metric']==EGRESS_METRIC
    assert window_dashboard(window,now+timedelta(minutes=20))==(fresh,expires)
    reject(lambda:window_dashboard(window,now+timedelta(minutes=20),fresh=True))
    reject(lambda:window_dashboard(window,expires))
    reject(lambda:window_dashboard(window,now-timedelta(seconds=1)))
    reject(lambda:window_dashboard(window|{'expires_utc':(expires+timedelta(seconds=1)).isoformat()},now))
    reject(lambda:window_dashboard(window|{'egress_metric':'all-sdk-wire-bytes'},now))
    reject(lambda:make_window(fresh|{'out_of_pocket_limit_usd':1},now,expires))
    reject(lambda:make_window(fresh|{'storage_allowance_bytes':0},now,expires))
    original=fresh.copy()
    fresh['storage_upper_bytes']=147*GIB
    assert window['dashboard']==original
    plan=CompactCapacity(224*1024**2,146*GIB,0,0,0)
    # Freeze wall clock for exact deterministic boundary tests. Monotonic
    # deadlines are deliberately shorter than the remaining absolute time.
    with patch('modal_compact_completion.datetime') as clock:
        clock.fromisoformat.side_effect=datetime.fromisoformat
        clock.now.return_value=now+timedelta(minutes=20)
        admit(plan,window,monotonic()+60)
        reject(lambda:admit(plan,window,monotonic()+600))
        reject(lambda:admit(plan,window,monotonic()+60,fresh=True))
        reject(lambda:admit(replace(plan,storage_used=147*GIB),window,monotonic()+60))
        reject(lambda:admit(replace(plan,outstanding_storage=4*GIB),window,monotonic()+60))
        reject(lambda:admit(replace(plan,outstanding_egress=GIB),window,monotonic()+60))
    # The legacy ingress guard remains fresh throughout its own execution.
    with patch('modal_dependency_ingress.datetime') as clock:
        clock.fromisoformat.side_effect=datetime.fromisoformat
        clock.now.return_value=now+timedelta(minutes=20)
        reject(lambda:owner_gate(original,monotonic()+60))
    assert plan.transfer_reserve==4*plan.remote_bytes+32*1024**2
    print('COMPACT_IMMUTABLE_ADMISSION_WINDOW_AND_UNCHANGED_CAPS_PASS',flush=True)
    ro={'sandbox_id':READONLY_VM,'readonly_mount':True,'terminated':True}
    generation='layer-compact-dedup-qualification-20261204-routing-fixed-once'
    sha='a'*64;enc='b'*64
    ident=PINS|{'phase':'source-prepared','prepared_source_sha256':sha,'kernel_sha256':'c'*64,'toolchain_sha256':'d'*64}
    raw=encode({'schema':1,'identity':ident,'chunks':[{'bytes':2110891,'sha256':enc}],'bytes':2110891,'sha256':enc})
    wr={'sandbox_id':WRITABLE_VM,'effective_writable_mount':True,'terminated':True,'independent_recovery':True,'synthetic_only':True,'wire_quota_verified':False,'generation':generation,'manifest_sha256':hashlib.sha256(raw).hexdigest(),'logical_sha256':sha,'encoded_bytes':2110891}
    vol=NS(object_id=p.REVIEWED_VOLUME_ID)
    modal=NS(Sandbox=NS(from_id=Mock(side_effect=lambda vm:NS(object_id=vm,poll=lambda:137))))
    read=Mock(return_value=raw)
    with patch.object(p,'absent') as absent, patch.object(p,'verify_five_failed_attempts') as five:
        p.verify_runtime_bindings(modal,vol,ro,wr,read)
        assert [c.args[0] for c in modal.Sandbox.from_id.call_args_list]==[READONLY_VM,FAILED_VM,WRITABLE_VM]
        assert [c.args[1] for c in absent.call_args_list]==[prefix(FAILED_GEN),prefix(CONSUMED_GEN),p.control(p.GEN),prefix(p.GEN)]
        read.assert_called_once_with(prefix(generation)+'manifest.json',16384)
        five.assert_called_once_with(modal,vol,read)
        five.side_effect=ValueError('fixture consumed attempt changed')
        reject(lambda:p.verify_runtime_bindings(modal,vol,ro,wr,read))
        five.side_effect=None
        reject(lambda:p.verify_runtime_bindings(modal,NS(object_id='vo-other'),ro,wr,read))
        reject(lambda:p.verify_runtime_bindings(modal,vol,ro,wr|{'generation':p.GEN},read))
        reject(lambda:p.verify_runtime_bindings(modal,vol,ro,wr|{'wire_quota_verified':True},read))
        reject(lambda:p.verify_runtime_bindings(modal,vol,ro,wr,lambda *_:raw+b'x'))
        absent.side_effect=ValueError('existing preparation generation')
        reject(lambda:p.verify_runtime_bindings(modal,vol,ro,wr,read))
    modal.Sandbox.from_id.side_effect=lambda vm:NS(object_id=vm,poll=lambda:None)
    reject(lambda:p.verify_runtime_bindings(modal,vol,ro,wr,read))
    reject(p.require_runtime_qualification)
    print('PREPARATION_CURRENT_RUNTIME_BINDINGS_PASS; PRODUCTION_LAUNCH_LOCK_PRESERVED',flush=True)
if __name__=='__main__':main()
