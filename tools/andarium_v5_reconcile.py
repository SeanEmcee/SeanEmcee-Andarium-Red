"""Only observe the closed build hour and the API billing lag. Never allocate."""
from datetime import datetime,timezone,timedelta
from decimal import Decimal as D
import os
from pathlib import Path
import sys
import time

sys.path.extend([str(Path(__file__).resolve().parent), str(Path(os.environ['RUNNER_TEMP'])/'observer')])
import modal
from andarium_v5_cycle import past_cost,require
from modal_vm_qualification import inspect_provider
import modal_compact_credit_budget as finance


def classify(value):
    for label,ref in [('PREVIOUS',D('1.31')),('POSTED',D('3.82'))]:
        if abs(value-ref)<D('0.01'):
            return label
    if D('1.31')<value<D('3.82'):
        return 'PARTIAL'
    return 'OTHER'


def report():
    t=datetime(2026,12,19,3,tzinfo=timezone.utc)
    require(datetime.now(timezone.utc).date()==t.date() and modal.__version__=='1.6.4','scope')
    w=modal.Workspace.from_context()
    w.hydrate()
    require(w.name=='seanemcee' and os.environ['MODAL_ENVIRONMENT']=='main','workspace')
    app=inspect_provider(modal)
    previous=modal.Sandbox.from_id('sb-01MA65TYJYSVX0NG2T1CHHK9K8')
    require(type(previous.poll()) is int and not list(modal.Sandbox.list()),'unresolved')
    before=past_cost(app,t.replace(day=1,hour=0),t)
    window=past_cost(app,t,t+timedelta(hours=1))
    print('PRIOR_CYCLE',classify(before),'CLOSED_BUILD_MATCH',abs(window-D('2.51'))<D('.01'),
          'APP_TOTAL',classify(window+before),flush=True)
    for sample in range(9):
        obs=finance.validate_observation(finance.observation(w.billing.summary(cycle='2026-12')))
        used=finance.number(obs['compute_upper'])
        credit=-finance.number(obs['adjustments']['Credits'])
        apps=finance.number(obs['resources']['Deployed Apps'])
        print('OBSERVATION',sample,'ZERO_BILLED','METER',classify(used),'CREDIT',classify(credit),
              'APPS',classify(apps),'MATCH_APP_TOTAL',abs(apps-(window+before))<D('.01'),
              'COVERED',abs(used-credit)<=D('.02'),flush=True)
        if classify(used)=='POSTED' and abs(used-credit)<=D('.02') and abs(apps-(window+before))<D('.01'):
            print('MATCH_CONFIRMED_NO_LAUNCH')
            return
        if 'OTHER' in (classify(used),classify(apps),classify(credit)) or sample==8:
            break
        time.sleep(110)
    raise ValueError('unmatched')


if __name__=='__main__':
    try:
        report()
    except Exception as exc:
        raise SystemExit('UNRECONCILED_NO_LAUNCH '+type(exc).__name__) from None
