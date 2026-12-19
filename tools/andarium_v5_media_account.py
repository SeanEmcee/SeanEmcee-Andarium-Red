"""One read-only check, compare the idle workspace to the closed hour of the 1e393e6 build."""
from datetime import datetime, timezone, timedelta
from decimal import Decimal as D, ROUND_CEILING
import os
from pathlib import Path
import sys

sys.path.extend([str(Path(__file__).resolve().parent), str(Path(os.environ['RUNNER_TEMP'])/'observer')])
import modal
from andarium_v5_cycle import require
from modal_vm_qualification import inspect_provider
import modal_compact_credit_budget as finance


def report():
    t = datetime(2026,12,19,11,tzinfo=timezone.utc)
    end = t.replace(hour=12)
    require(end <= datetime.now(timezone.utc) < end.replace(hour=13)
            and modal.__version__=='1.6.4' and os.environ['MODAL_ENVIRONMENT']=='main','scope')
    ws = modal.Workspace.from_context()
    ws.hydrate()
    require(ws.name=='seanemcee','workspace')

    def read():
        obs = finance.validate_observation(finance.observation(ws.billing.summary(cycle='2026-12')))
        used = finance.number(obs['compute_upper'])
        require(finance.number(obs['gross']) <= 30 and used <= 30 and
                abs(used+finance.number(obs['adjustments']['Credits'])) <= D('.02'),'exposure')
        print('DEPLOYED',finance.number(obs['resources']['Deployed Apps']),
              'CREDITS_APPLIED',-finance.number(obs['adjustments']['Credits']),
              'UPPER',used,flush=True)
        return used

    initial = read()
    app = inspect_provider(modal)
    sid = 'sb-01MA70518GN28F1C33D5P7RX2Z'
    job = modal.Sandbox.from_id(sid)
    require(job.object_id==sid and type(job.poll()) is int,'unresolved writer')
    print('MEDIA_WRITER_TERMINATED_ZERO_BILLED')
    def costs(label, start, finish):
        charged, parts = D(0), D(0)
        exact = True
        while start < finish:
            until = min(finish,start+timedelta(days=7))
            # The SDK accepts whole-hour boundaries. Leave the current
            # interval open as in the V5 IPC observer.
            args = {} if until > end else {'until': until}
            for row in app.sandboxes.stats(since=start, **args):
                values = tuple(row.cost_by_resource.values())
                require(values and all(type(x) is D and x.is_finite() and 0<=x<=30
                            for x in (row.cost,)+values),'invalid price')
                subtotal = sum(values,D(0))
                exact = exact and row.cost==subtotal
                charged += row.cost
                parts += subtotal
            start = until
        print('RESOURCE_CHECK',label,'TOTAL',charged,'COMPONENTS',parts,'EXACT',exact,flush=True)
        return charged,exact
    first = t.replace(day=1,hour=0)
    prior,a = costs('PRIOR',first,t)
    hour,b = costs('HOUR',t,end)
    total,c = costs('CYCLE',first,end)
    now = datetime.now(timezone.utc)
    later,d = costs('AFTER_CLOSE',end,now)
    current,e = costs('TO_DATE',first,now)
    used = read()
    require(not list(modal.Sandbox.list()),'concurrent activity')
    print('IDLE_ZERO_BILLED_ANCILLARY_COVERED','WORKSPACE_UPPER',used,flush=True)
    require(prior == D('9.20467035'),'historical time window changed')
    exposure = max(initial,used,current,total,prior+hour+later)-prior
    require(0 < exposure <= D('11.97227220'),'missing charge or reservation exceeded')
    amount = exposure.quantize(D('.01'),rounding=ROUND_CEILING)
    print('WORKSPACE_MINUS_APP',used-current,'CONSERVATIVE_DEBIT',amount,
          'PROVISIONAL_CEILING_BEFORE_HOLDS',D('14.08')-amount,flush=True)
    print('OBSERVATION_ONLY_NO_RESERVE_RELEASE',flush=True)
    require(a and b and c and d and e,'resource mismatch')
    require(initial==used and later==0 and current==total and hour>0,'meter still changing')
    require(abs(prior+hour-total)<D('.01') and abs(used-total)<D('.01'),'meters differ')
    print('CLOSED_HOUR_MEDIA_USD_ROUNDED_UP',amount,flush=True)
    print('APP_WORKSPACE_MATCH_WITHIN_CENT')
    print('NOMINAL_CREDIT_ONLY_RESIDUAL_BEFORE_HOLDS_USD',D('14.08')-amount)


if __name__=='__main__':
    try:
        report()
    except Exception as e:
        raise SystemExit('OBSERVATION_UNVERIFIED '+type(e).__name__) from None
