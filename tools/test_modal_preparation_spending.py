"""Targeted spending regression; no credentials, SDK calls or allocations."""
import ast
from contextlib import ExitStack, redirect_stdout
from decimal import Decimal as D
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
from time import monotonic
from types import SimpleNamespace as NS
from unittest.mock import patch, Mock

import modal_prepare_once as m

BASE='9a7fb61673dfb573f7940989fc5feb1144753c34'
BASELINE=D('1.52507752')
RATES={'cpu_hour_cost_sandbox':D('0.141912'),
       'mem_gib_hour_cost_sandbox':D('0.024012'),
       'volume_storage_gib_month_cost':D('0.09'),
       'egress_gib_cost':D('0.04')}
EVIDENCE={'storage_upper_bytes':150*m.GIB,'egress_upper_bytes':m.GIB,
          'storage_allowance_bytes':1024*m.GIB,'egress_allowance_bytes':1024*m.GIB}
RESERVE=D('1.33603200')


def reject(fn,kind=ValueError):
    try: fn()
    except kind: return
    raise AssertionError('unsafe spending or success accepted')


def workspace(meters,billed=D(0),rates=RATES):
    sequence=iter(meters)
    summary=Mock(side_effect=lambda **kw:NS(metered_cost=next(sequence),billed_cost=billed))
    return NS(name='seanemcee',hydrate=lambda:None,
              billing=NS(summary=summary,rates=Mock(return_value=rates)))


def arithmetic():
    # Execute the exact previous bill() and independent estimate statements.
    source=subprocess.check_output(['git','show',BASE+':tools/modal_prepare_once.py'],text=True)
    tree=ast.parse(source)
    old_bill=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='bill')
    old_run=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='run')
    start=next(i for i,n in enumerate(old_run.body) if ast.unparse(n).startswith('cpu, ram = rates_per_second'))
    ns=dict(vars(m),w=workspace([BASELINE+D(2)]))
    exec(compile(ast.Module(body=[old_bill,*old_run.body[start:start+3]],type_ignores=[]),
                 'old','exec'),ns)
    assert ns['estimate']==RESERVE
    assert ns['bill'](ns['w'],BASELINE)==BASELINE+D(2)
    assert m.spending_reservation(EVIDENCE,RATES)==RESERVE
    reject(lambda:m.check_reservation(workspace([BASELINE+D(2)]),BASELINE,RESERVE))
    assert m.check_reservation(workspace([BASELINE+D('1.663968')]),BASELINE,RESERVE)==BASELINE+D('1.663968')
    reject(lambda:m.check_reservation(workspace([BASELINE+D('1.663969')]),BASELINE,RESERVE))
    # Prior monthly rule accepts $22 but the complete projected reserve does not.
    reject(lambda:m.check_reservation(workspace([D(22)]),D(22),RESERVE))
    assert m.check_reservation(workspace([D('21.663968')]),D('21.663968'),RESERVE)==D('21.663968')
    for kind,bound in [('storage',m.STORAGE_RESERVE),('egress',m.EGRESS_CAP)]:
        exact=EVIDENCE|{kind+'_upper_bytes':1024*m.GIB-bound}
        assert m.spending_reservation(exact,RATES)==RESERVE
        reject(lambda:m.spending_reservation(exact|{kind+'_upper_bytes':1024*m.GIB-bound+1},RATES))
        reject(lambda:m.spending_reservation(EVIDENCE|{kind+'_allowance_bytes':0},RATES))
    for key in ('egress_gib_cost','volume_storage_gib_month_cost'):
        for invalid in (None,D('NaN'),D('-0.01'),D(0),0.04):
            reject(lambda:m.spending_reservation(EVIDENCE,RATES|{key:invalid}))
    reject(lambda:m.spending_reservation(EVIDENCE,RATES|{'cpu_hour_cost_sandbox':D('0.5')}))
    for v in (None,D('NaN'),D(-1),D('1.51')):
        reject(lambda:m.check_reservation(workspace([BASELINE]),BASELINE,v))
    print('COMBINED_SPENDING_PRIOR_DEFECT_REPRODUCED_AND_REJECTED; EXACT_CAP_BOUNDARIES_AND_ANCILLARY_ALLOWANCES_PASS',flush=True)


def precreate():
    # Exercise the actual owning launch function through the exclusive
    # marker boundary. All provider objects are inert fixtures.
    root_raw=b'fixture-root'
    root_seal=hashlib.sha256(root_raw).hexdigest()
    def read(vol,key,cap):
        if key==m.ROOT_PREFIX+'manifest.json': return root_raw
        if key=='andarium-snapshot/snapshot_verified.json':
            return m.encode({'image_id':m.SNAPSHOT,'manifest_projects_verified_before_snapshot':1239})
        return b'fixture'
    def invoke(meters,marker=False,drift=False):
        w=workspace(meters)
        if drift:
            w.billing.rates.side_effect=[RATES,RATES|{'cpu_hour_cost_sandbox':D('0.15')}]
        vol=object()
        create=Mock(side_effect=RuntimeError('fixture create boundary reached'))
        modal=NS(Volume=NS(from_name=lambda *a,**k:vol),
                 Image=NS(from_id=lambda ident:NS(object_id=ident)),
                 Sandbox=NS(create=create))
        writer=Mock()
        with ExitStack() as stack:
            for key,value in {'read_bounded':read,'pins':Mock(),'verify_receipts':Mock(),
                'ROOT_SEAL':root_seal,'verify_prior_attempts':Mock(),'absent':Mock(),
                'authorized_duration':lambda *a:1200,'admission':Mock(),
                'verify_idle':Mock(),'put_once':writer}.items():
                stack.enter_context(patch.object(m,key,value))
            stack.enter_context(patch.dict(m.os.environ,{'GITHUB_SHA':'d'*40}))
            reject(lambda:m.execute_attempt(modal,w,None,EVIDENCE,BASELINE,RESERVE))
        assert writer.call_count==int(marker)
        create.assert_not_called()
    invoke([BASELINE,BASELINE+D(2)])
    invoke([BASELINE,BASELINE,BASELINE+D(2)],marker=True)
    invoke([BASELINE,BASELINE],marker=True,drift=True)
    print('ACTUAL_PREMARKER_AND_PRECREATE_COMBINED_GATE_PASS; RATE_DRIFT_REJECTED; NO_PROVIDER_ACCESS',flush=True)


def final_observation():
    # Actual final reconciliation calls billing even on failed/ambiguous
    # termination evidence; verify that no success marker escapes.
    for mode in ('ok','active','inventory_error','billing_error','over_cap','positive_bill'):
        idle=Mock(side_effect=OSError('inventory unavailable') if mode=='inventory_error' else None)
        modal=NS(Sandbox=NS(list=lambda:[object()] if mode=='active' else []))
        w=workspace([BASELINE+D(2) if mode=='over_cap' else BASELINE],
                    billed=D('0.01') if mode=='positive_bill' else D(0))
        if mode=='billing_error': w.billing.summary.side_effect=OSError('billing unavailable')
        out=io.StringIO()
        with patch.object(m,'verify_idle',idle),redirect_stdout(out):
            if mode=='ok': m.reconcile_attempt(modal,w,BASELINE,RESERVE)
            else: reject(lambda:m.reconcile_attempt(modal,w,BASELINE,RESERVE),(ValueError,OSError))
        assert w.billing.summary.call_count==1
        assert ('FINAL_BILLING_AND_IDLE_OBSERVATION_PASS' in out.getvalue())==(mode=='ok')
        assert ('FINAL_RECONCILIATION_UNVERIFIED_OR_REJECTED' in out.getvalue())==(mode!='ok')

    for mode in ('success','failed_marker','failed_create','failed_producer','failed_reconciliation','late'):
        w=workspace([BASELINE,BASELINE])
        if mode=='failed_reconciliation': w.billing.summary.side_effect=[NS(metered_cost=BASELINE,billed_cost=D(0)),OSError('billing unavailable')]
        modal=NS(Workspace=NS(from_context=lambda:w),Sandbox=NS(list=lambda:[]))
        pins={'source':'d'*40,'generation':m.GEN}
        outcome=Mock(return_value=(pins,monotonic()+30 if mode!='late' else monotonic()-1))
        if mode in ('failed_marker','failed_create','failed_producer'):
            outcome.side_effect=RuntimeError(mode)
        out=io.StringIO()
        with ExitStack() as stack:
            for key,value in {'load_authorization':lambda *a:EVIDENCE,'admission':Mock(),
                'authorized_duration':Mock(),'inspect_provider':Mock(),'verify_idle':Mock(),
                'execute_attempt':outcome}.items():
                stack.enter_context(patch.object(m,key,value))
            stack.enter_context(patch.object(m.importlib.metadata,'version',return_value='1.6.4'))
            stack.enter_context(patch.object(m.shutil,'disk_usage',return_value=NS(free=100*m.GIB)))
            stack.enter_context(patch.dict(sys.modules,{'modal':modal}))
            stack.enter_context(redirect_stdout(out))
            if mode=='success': m.run()
            else: reject(m.run,(RuntimeError,OSError,TimeoutError))
        assert w.billing.summary.call_count==2
        assert ('RECOVERY_RECEIPT_PINS=' in out.getvalue())==(mode=='success')
        if mode=='success':
            assert out.getvalue().index('FINAL_BILLING_AND_IDLE_OBSERVATION_PASS')<out.getvalue().index('RECOVERY_RECEIPT_PINS=')
    print('FAILED_ATTEMPT_FINAL_BILLING_AND_IDLE_RECONCILIATION_PASS; LATE_OR_UNVERIFIED_COMPLETION_BLOCKS_RECOVERY_PINS',flush=True)


if __name__=='__main__':
    arithmetic()
    precreate()
    final_observation()
