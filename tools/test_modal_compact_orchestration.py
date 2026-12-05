"""Targeted regressions for concrete final orchestration defects."""
import ast
from contextlib import ExitStack, nullcontext
from pathlib import Path
import subprocess
from time import monotonic
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import modal_compact_layer as layer
import modal_compact_topology as topology
import modal_compact_provider as provider
import modal_compact_guest as guest
from modal_compact_runtime import PhaseBudget
from modal_compact_topology import CompactCapacity,GIB
from modal_checkpoint_transport import prefix

BASE='86c324cf3c840d4d0e839481e3209b1edebc342c'
GEN=provider.GEN
PLAN=CompactCapacity(8*1024**2,146*GIB,0,0,0)

def old_function(module,name):
    raw=subprocess.check_output(['git','show',BASE+':tools/'+module.__name__+'.py'],text=True)
    fn=next(n for n in ast.parse(raw).body if isinstance(n,ast.FunctionDef) and n.name==name)
    ns=dict(vars(module))
    exec(compile(ast.Module(body=[fn],type_ignores=[]),'prior','exec'),ns)
    return ns[name]

def reject(fn):
    try:fn()
    except ValueError:return
    raise AssertionError('unsafe operation accepted')

def commit_scope():
    volume=Path('/fixture-volume');writer=Path('/fixture-writer')
    image=Path('/fixture-image');scratch=Path('/fixture-scratch')
    end=monotonic()+120
    calls=[]
    drift=[False]
    def mount_id(path,*,readonly,provider_root=False):
        return 9 if path==volume and drift[0] else 1 if path==volume else 2
    def run(deadline,*args):
        calls.append(args)
        return b''
    old=old_function(layer,'publish_scoped')
    # Prior function has a separate globals dictionary. Set the same inert
    # call boundaries in both copies; no mount or provider operation here.
    replacements={'real_directory':Mock(),'mounted':lambda p:True,
        'run':run,'ScopedMountStore':lambda *a:nullcontext(object()),
        'capture':lambda *a,**kw:('a'*64,123)}
    args=(writer,GEN,{},image,64*1024**2,PLAN.encoded_cap,PLAN.remote_bytes,end,20)
    kw=dict(scratch=scratch,capacity=PLAN,volume=volume,inputs=[],producer_roots=[])
    with ExitStack() as s:
        for k,v in replacements.items():
            s.enter_context(patch.object(layer,k,v))
            old.__globals__[k]=v
        s.enter_context(patch.object(layer.os,'statvfs',return_value=NS(f_flag=0)))
        s.enter_context(patch.object(layer.os.path,'samefile',return_value=True))
        s.enter_context(patch.object(topology,'qualify_views',return_value=(1,2)))
        s.enter_context(patch.object(topology,'mount_identity',side_effect=mount_id))
        assert old(*args,**kw)==('a'*64,123)
        assert calls[-1]==('sync',str(writer))
        calls.clear()
        assert layer.publish_scoped(*args,**kw)==('a'*64,123)
        assert calls[-1]==('sync',str(volume))
        calls.clear();drift[0]=True
        reject(lambda:layer.publish_scoped(*args,**kw))
        assert not any(x[0]=='sync' for x in calls)
    print('PRIOR_BIND_ALIAS_COMMIT_REPRODUCED; PROVIDER_ROOT_COMMIT_AND_IDENTITY_GATE_PASS',flush=True)

def writer_cleanup():
    old=old_function(provider,'execute_bound')
    old.__globals__['require_runtime_qualification']=lambda:None
    budget=PhaseBudget(90,20,90)
    def transaction():
        tx=provider.CompactTransaction.__new__(provider.CompactTransaction)
        tx.state='bound';tx.deadline=monotonic()+1200;tx.writer_id='sb-expected'
        tx.verify_activation=Mock()
        tx.check_spending=Mock();tx.reconcile=Mock()
        wrong=NS(object_id='sb-unrelated',poll=Mock(return_value=None),terminate=Mock())
        tx.modal=NS(Sandbox=NS(from_id=lambda x:wrong,list=lambda:[wrong]))
        return tx,wrong
    tx,wrong=transaction()
    reject(lambda:old(tx,budget))
    wrong.terminate.assert_called_once_with(wait=True)
    tx,wrong=transaction()
    tx.verify_activation.side_effect=ValueError('fixture activation refused')
    reject(lambda:provider.execute_bound(tx,budget))
    tx.check_spending.assert_not_called();tx.reconcile.assert_not_called();wrong.terminate.assert_not_called()
    tx,wrong=transaction()
    # Authenticate at the current instance boundary, not the obsolete
    # global function. Both tests remain completely inert provider fixtures.
    reject(lambda:provider.execute_bound(tx,budget))
    tx.verify_activation.assert_called_once_with(fresh=False)
    wrong.terminate.assert_not_called()
    tx.reconcile.assert_called_once()
    assert tx.state=='failed'
    print('PRIOR_UNRELATED_WRITER_CLEANUP_REPRODUCED_AND_REJECTED; RECONCILIATION_PASS',flush=True)

def writer_deadline():
    old=old_function(guest,'run_guest')
    budget=PhaseBudget(90,20,90)
    end=monotonic()+1200
    cleanup=[]
    volume=Path(guest.VOLUME_MOUNT);views=Path('/fixture-views')
    writer=Path('/fixture-writer');scratch=Path('/fixture-scratch')
    args=dict(volume=volume,views=views,writer=writer,scratch=scratch,generation=GEN,
              plan=PLAN,evidence={},budget=budget,deadline=end)
    replacements={'admit':Mock(),'real_directory':Mock(),
        'setup_views':lambda *a:(writer,), 'mount_identity':Mock(),
        'preflight_inputs':Mock(),'prepare_publish':lambda **kw:{'fixture':True},
        'command':lambda deadline,*args:cleanup.append((deadline,args))}
    with ExitStack() as s:
        for k,v in replacements.items():
            s.enter_context(patch.object(guest,k,v));old.__globals__[k]=v
        s.enter_context(patch.object(guest.os,'geteuid',return_value=0))
        s.enter_context(patch.object(guest.os,'uname',return_value=NS(machine='x86_64')))
        s.enter_context(patch.object(guest.os.path,'samefile',return_value=True))
        assert old(**args)=={'fixture':True}
        assert cleanup==[(end,('umount',str(writer)))]
        cleanup.clear()
        assert guest.run_guest(**args)=={'fixture':True}
        assert cleanup==[(end-budget.independent_seconds,('umount',str(writer)))]
    print('PRIOR_CLEANUP_OVERLAP_REPRODUCED; INDEPENDENT_PHASE_RESERVATION_PASS',flush=True)

if __name__=='__main__':
    commit_scope();writer_cleanup();writer_deadline()
