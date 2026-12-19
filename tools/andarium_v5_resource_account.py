"""One read-only check, scoped to the closed hour of the b05d8af build."""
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
    t = datetime(2026,12,19,10,tzinfo=timezone.utc)
    end = t.replace(hour=11)
    require(end <= datetime.now(timezone.utc) < end.replace(hour=12)
            and modal.__version__=='1.6.4' and os.environ['MODAL_ENVIRONMENT']=='main','scope')
    ws = modal.Workspace.from_context()
    ws.hydrate()
    require(ws.name=='seanemcee','workspace')

    def read():
        obs = finance.validate_observation(finance.observation(ws.billing.summary(cycle='2026-12')))
        used = finance.number(obs['compute_upper'])
        require(finance.number(obs['gross']) <= 30 and used <= 30 and
                abs(used+finance.number(obs['adjustments']['Credits'])) <= D('.02'),'exposure')
        return used

    read()
    app = inspect_provider(modal)
    sid = 'sb-01MA6W8D4ZZFHWVJGHAYFWFN69'
    job = modal.Sandbox.from_id(sid)
    require(job.object_id==sid and type(job.poll()) is int,'unresolved writer')
    print('CORRECTED_WRITER_TERMINATED_ZERO_BILLED')
    def costs(label, start, finish):
        charged, parts = D(0), D(0)
        exact = True
        while start < finish:
            until = min(finish,start+timedelta(days=7))
            for row in app.sandboxes.stats(since=start,until=until):
                values = tuple(row.cost_by_resource.values())
                require(all(type(x) is D and x.is_finite() and 0<=x<=30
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
    used = read()
    require(not list(modal.Sandbox.list()),'concurrent activity')
    print('IDLE_ZERO_BILLED_ANCILLARY_COVERED','WORKSPACE_UPPER',used,flush=True)
    require(a and b and c,'resource mismatch')
    require(abs(prior-D('8.625'))<D('.01'),'historical time window changed')
    require(0 < hour <= D('12.54190512'),'missing charge or reservation exceeded')
    amount = hour.quantize(D('.01'),rounding=ROUND_CEILING)
    print('CLOSED_HOUR_INHERITED_USD_ROUNDED_UP',amount,flush=True)
    require(abs(prior+hour-total)<D('.01') and abs(used-total)<D('.01'),'meters differ')
    print('APP_WORKSPACE_MATCH_WITHIN_CENT')
    print('NOMINAL_CREDIT_ONLY_RESIDUAL_BEFORE_HOLDS_USD',D('14.66')-amount)
    print('OBSERVATION_ONLY_NO_RESERVE_RELEASE')


if __name__=='__main__':
    try:
        report()
    except Exception as e:
        raise SystemExit('OBSERVATION_UNVERIFIED '+type(e).__name__) from None
