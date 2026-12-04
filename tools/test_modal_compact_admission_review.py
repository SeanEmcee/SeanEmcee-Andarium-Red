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

def reject(fn):
    try:fn()
    except ValueError:return
    raise AssertionError('unsafe preparation admission accepted')

def main():
    now=datetime(2026,12,4,21,16,0,tzinfo=timezone.utc)
    fresh={'observed_utc':now.isoformat()}
    # The previous duration helper alone admits a window which will fail
    # the repeated owner_gate freshness check before completion.
    old=authorized_duration(fresh,now)
    assert old>900
    reject(lambda:p.check_preparation_window(fresh,old,now))
    assert p.check_preparation_window(fresh,900,now)==900
    reject(lambda:p.check_preparation_window(fresh,900,now+timedelta(seconds=1)))
    reject(lambda:p.check_preparation_window(fresh,899,now))
    reject(lambda:p.check_preparation_window({'observed_utc':(now+timedelta(seconds=1)).isoformat()},900,now))
    print('PREPARATION_FRESHNESS_CONFLICT_REPRODUCED_AND_REJECTED_BEFORE_PROVIDER_ACCESS',flush=True)
    ro={'sandbox_id':READONLY_VM,'readonly_mount':True,'terminated':True}
    generation='layer-compact-dedup-qualification-20261204-routing-fixed-once'
    sha='a'*64;enc='b'*64
    ident=PINS|{'phase':'source-prepared','prepared_source_sha256':sha,'kernel_sha256':'c'*64,'toolchain_sha256':'d'*64}
    raw=encode({'schema':1,'identity':ident,'chunks':[{'bytes':2110891,'sha256':enc}],'bytes':2110891,'sha256':enc})
    wr={'sandbox_id':WRITABLE_VM,'effective_writable_mount':True,'terminated':True,'independent_recovery':True,'synthetic_only':True,'wire_quota_verified':False,'generation':generation,'manifest_sha256':hashlib.sha256(raw).hexdigest(),'logical_sha256':sha,'encoded_bytes':2110891}
    vol=NS(object_id=p.REVIEWED_VOLUME_ID)
    modal=NS(Sandbox=NS(from_id=Mock(side_effect=lambda vm:NS(object_id=vm,poll=lambda:137))))
    read=Mock(return_value=raw)
    with patch.object(p,'absent') as absent:
        p.verify_runtime_bindings(modal,vol,ro,wr,read)
        assert [c.args[0] for c in modal.Sandbox.from_id.call_args_list]==[READONLY_VM,FAILED_VM,WRITABLE_VM]
        assert [c.args[1] for c in absent.call_args_list]==[prefix(FAILED_GEN),prefix(CONSUMED_GEN),p.control(p.GEN),prefix(p.GEN)]
        read.assert_called_once_with(prefix(generation)+'manifest.json',16384)
        reject(lambda:p.verify_runtime_bindings(modal,NS(object_id='vo-other'),ro,wr,read))
        reject(lambda:p.verify_runtime_bindings(modal,vol,ro,wr|{'generation':p.GEN},read))
        reject(lambda:p.verify_runtime_bindings(modal,vol,ro,wr|{'wire_quota_verified':True},read))
        reject(lambda:p.verify_runtime_bindings(modal,vol,ro,wr,lambda *_:raw+b'x'))
        absent.side_effect=ValueError('existing preparation generation')
        reject(lambda:p.verify_runtime_bindings(modal,vol,ro,wr,read))
    modal.Sandbox.from_id.side_effect=lambda vm:NS(object_id=vm,poll=lambda:None)
    reject(lambda:p.verify_runtime_bindings(modal,vol,ro,wr,read))
    reject(p.require_runtime_qualification)
    print('PREPARATION_CURRENT_RUNTIME_BINDINGS_PASS; AGGREGATE_TRANSFER_LOCK_PRESERVED',flush=True)
if __name__=='__main__':main()
