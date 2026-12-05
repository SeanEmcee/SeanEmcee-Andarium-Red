"""Compact spending boundary regression; no provider access."""
from decimal import Decimal as D
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch
import modal_compact_provider as p
from modal_prepare_once import check_reservation
from datetime import datetime,timedelta,timezone
from modal_compact_completion import make_window
from modal_compact_topology import GIB
from modal_dependency_ingress import encode
from test_modal_compact_credit_budget import proof,summary,RATES,RATE as CREDIT_RATE,GROSS

RATE=D('1.33603200')

def reject(fn):
    try:fn()
    except ValueError:return
    raise AssertionError('unsafe monthly exposure accepted')

def workspace(meter,billed='0'):
    summary=Mock(return_value=NS(metered_cost=D(meter),billed_cost=D(billed)))
    return NS(billing=NS(summary=summary))

def main():
    # Previous guard accepted this demonstrably over-reserved monthly case.
    w=workspace('17.00000001')
    assert check_reservation(w,D('17.00000001'),RATE)==D('17.00000001')
    reject(lambda:p.check_compact_reservation(w,D('17.00000001'),RATE))
    # Historical revised-limit diagnostic only, not current production admission.
    assert p.check_compact_reservation(workspace('14.5'),D('14.5'),RATE)==D('14.5')
    reject(lambda:p.check_compact_reservation(workspace('14.50000001'),D('14.50000001'),RATE))
    assert p.check_compact_reservation(workspace('1.94932453'),D('1.94932453'),RATE)==D('1.94932453')
    reject(lambda:p.check_compact_reservation(workspace('17.01'),D('17'),RATE))
    reject(lambda:p.check_compact_reservation(workspace('2.00','0.01'),D('2'),RATE))
    reject(lambda:p.check_compact_reservation(workspace('4.00'),D('2'),RATE))
    reject(lambda:p.check_compact_reservation(workspace('1.90'),D('2'),RATE))
    reject(lambda:p.check_compact_reservation(workspace('2'),D('2'),D('1.51')))
    modal=NS(Sandbox=NS(list=Mock(return_value=[])))
    with patch.object(p,'verify_idle'):
        p.reconcile_compact(modal,workspace('14.5'),D('14.5'),RATE)
        reject(lambda:p.reconcile_compact(modal,workspace('17.01'),D('17'),RATE))
    w=workspace('2')
    with patch.object(p,'verify_idle',side_effect=ValueError('fixture active runtime')):
        reject(lambda:p.reconcile_compact(modal,w,D('2'),RATE))
    w.billing.summary.assert_called_once_with(cycle='2026-12')
    tx=p.CompactTransaction.__new__(p.CompactTransaction)
    now=datetime.now(timezone.utc)
    dash={'workspace':'seanemcee','observed_utc':now.isoformat(),'storage_upper_bytes':146*GIB,'egress_upper_bytes':0,
          'storage_allowance_bytes':1024*GIB,'egress_allowance_bytes':1024*GIB,
          'included_compute_usd':30,'monthly_limit_usd':30,'out_of_pocket_limit_usd':0}
    tx.evidence=make_window(dash,now,now+timedelta(seconds=1600));tx._window_bytes=encode(tx.evidence)
    tx.credit_budget=proof(tx.evidence);tx._credit_budget_bytes=encode(tx.credit_budget)
    tx.modal=modal;tx.initial=GROSS;tx.estimate=CREDIT_RATE
    tx.workspace=NS(billing=NS(summary=Mock(return_value=summary(D('.92'))),rates=Mock(return_value=RATES)))
    with patch.object(p,'verify_idle'):
        reject(tx.reconcile)
    reject(p.require_runtime_qualification)
    print('COMPACT_PRIOR_EXPOSURE_AND_FINAL_RECONCILIATION_PASS; TRANSFER_LOCK_PRESERVED; NO_MODAL_ACCESS',flush=True)

if __name__=='__main__':main()
