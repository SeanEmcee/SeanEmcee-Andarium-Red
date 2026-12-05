"""Targeted snapshot-mount regression and exact candidate arithmetic.
No provider connection, allocation, or modification.
"""
import ast
from contextlib import ExitStack
from pathlib import Path
from decimal import Decimal,ROUND_CEILING
import subprocess
from time import monotonic
from datetime import datetime,timedelta,timezone
from test_modal_compact_credit_budget import RATE,proof
from modal_compact_completion import make_window
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch

import modal_compact_provider as p
import modal_compact_execution as execution
from modal_compact_runtime import PhaseBudget
from modal_compact_topology import CompactCapacity,GIB,MIB
from modal_prepare_guest import BASE as SNAPSHOT_PATH

BASE='d1efae14eaa6b31f31109dc0b30e55a229287fc0'
def cap(value):
    return int((Decimal(value)*GIB).to_integral_value(rounding=ROUND_CEILING))

def capacity():
    # One displayed increment of margin, not an exact meter or an approval.
    plan=CompactCapacity(224*MIB,cap('146.1'),0,cap('0.01'),0).validate()
    assert plan.remote_bytes==243335168
    assert plan.storage_used+plan.storage_reserve==159264499303
    assert plan.egress_used+plan.transfer_reserve==1017632523
    assert GIB-plan.egress_used-plan.transfer_reserve==56109301
    return plan

def reject(fn):
    try:fn()
    except ValueError:return
    raise AssertionError('unsafe source snapshot admitted')

def mount_regression(plan):
    raw=subprocess.check_output(['git','show',BASE+':tools/modal_compact_provider.py'],text=True)
    fn=next(n for n in ast.parse(raw).body if isinstance(n,ast.FunctionDef) and n.name=='execute_bound')
    ns=dict(vars(p));ns['require_runtime_qualification']=lambda:None
    exec(compile(ast.Module(body=[fn],type_ignores=[]),'prior','exec'),ns)
    budget=PhaseBudget(90,20,90)
    def invoke(fn,oid):
        tx=p.CompactTransaction.__new__(p.CompactTransaction)
        tx.state='bound';tx.deadline=monotonic()+1500;tx.writer_id='sb-fixture'
        tx.verify_activation=Mock();tx.writer_deadline=monotonic()+1200
        now=datetime.now(timezone.utc)
        tx.writer_expires_utc=(now+timedelta(seconds=1200)).isoformat()
        tx.source_root=Path('/fixture');tx.source='d'*40;tx.plan=plan;tx.evidence={}
        dash={'workspace':'seanemcee','observed_utc':now.isoformat(),'storage_upper_bytes':plan.storage_used,
              'egress_upper_bytes':plan.egress_used,'storage_allowance_bytes':1024*GIB,'egress_allowance_bytes':1024*GIB,
              'included_compute_usd':30,'monthly_limit_usd':30,'out_of_pocket_limit_usd':0}
        tx.evidence=make_window(dash,now,now+timedelta(seconds=1600));tx.credit_budget=proof(tx.evidence)
        tx.duration=1600;tx.estimate=RATE
        tx.check_spending=Mock();tx.reconcile=Mock();tx.terminated=Mock(return_value=True)
        tx.finish=Mock(return_value={'fixture':'pins'})
        writer=NS(object_id=tx.writer_id,poll=Mock(return_value=None),mount_image=Mock(),terminate=Mock())
        image=NS(object_id=oid)
        tx.modal=NS(Sandbox=NS(from_id=lambda x:writer,list=lambda:[writer]),Image=NS(from_id=Mock(return_value=image)))
        def run(*args,**kwargs):
            writer.mount_image.assert_called_once_with(str(SNAPSHOT_PATH),image)
            return {'fixture':'result'}
        with ExitStack() as s:
            s.enter_context(patch.object(p,'require_runtime_qualification'))
            s.enter_context(patch.object(execution,'source_bundle',return_value={'fixture.py':b'fixture'}))
            s.enter_context(patch.object(execution,'stage_and_execute',side_effect=run))
            s.enter_context(patch.object(p.subprocess,'check_output',return_value=b'fixture'))
            if fn is ns['execute_bound']:
                try:fn(tx,budget)
                except AssertionError:pass
                else:raise AssertionError('prior missing mount not reproduced')
                writer.mount_image.assert_not_called()
                tx.finish.assert_not_called()
            elif oid!=p.SNAPSHOT:
                reject(lambda:fn(tx,budget))
                writer.mount_image.assert_not_called()
                tx.finish.assert_not_called()
            else:
                assert fn(tx,budget)=={'fixture':'pins'}
                tx.modal.Image.from_id.assert_called_once_with(p.SNAPSHOT)
                writer.mount_image.assert_called_once_with(str(SNAPSHOT_PATH),image)
                tx.finish.assert_called_once_with({'fixture':'result'})
    invoke(ns['execute_bound'],p.SNAPSHOT)
    invoke(p.execute_bound,p.SNAPSHOT)
    invoke(p.execute_bound,'im-wrong')
    print('PINNED_SNAPSHOT_MOUNT_PRIOR_DEFECT_REPRODUCED_AND_REJECTED; FIXTURE_ONLY',flush=True)

if __name__=='__main__':
    plan=capacity()
    print('DASHBOARD_CANDIDATE_224_MIB_ARITHMETIC_PASS; NOT_ADMISSION',flush=True)
    mount_regression(plan)
