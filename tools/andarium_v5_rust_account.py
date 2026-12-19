"""One read-only check, compare the idle workspace to the open hour of the 51149ae build."""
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
    sid = 'sb-01MA7380VB77GH4R3AXSZDG23W'
    job = modal.Sandbox.from_id(sid)
    require(job.object_id==sid and type(job.poll()) is int,'unresolved writer')
    print('RUST_WRITER_TERMINATED_ZERO_BILLED')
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
    prior,a = costs('PRIOR',first,end)
    now = datetime.now(timezone.utc)
    hour,b = costs('OPEN_HOUR',end,now)
    current,c = costs('TO_DATE',first,now)
    # An empty object report is missing evidence, never a zero charge.
    rows = ws.billing.report(start=t,end=end,resolution='h')
    prior_id = 'sb-01MA70518GN28F1C33D5P7RX2Z'
    costs_for_id = [r.cost for r in rows if r.object_id == prior_id]
    require(all(type(v) is D and v.is_finite() and v >= 0 for v in costs_for_id),
            'bad object cost')
    print('PREVIOUS_BUILDER_HOUR',sum(costs_for_id,D(0)) if costs_for_id else 'UNAVAILABLE',
          'ROWS',len(rows),flush=True)
    used = read()
    require(not list(modal.Sandbox.list()),'concurrent activity')
    print('IDLE_ZERO_BILLED_ANCILLARY_COVERED','WORKSPACE_UPPER',used,flush=True)
    require(prior == D('9.97639172') and a,'previous total changed')
    # Preserve both prior workspace peaks even if either meter settles down.
    high = max(initial,used,D('10.46'))
    exposure = max(high-D('10.02406564'),hour,current-prior)
    require(0 < exposure <= D('11.15256624'),'missing charge or reservation exceeded')
    amount = exposure.quantize(D('.01'),rounding=ROUND_CEILING)
    print('OPEN_HOUR_HIGH_USD_ROUNDED_UP',amount,'PROVISIONAL_BEFORE_HOLDS',
          D('13.26')-amount,flush=True)
    print('OBSERVATION_ONLY_NO_RESERVE_RELEASE',flush=True)
    if not (b and c and prior+hour==current and current==used):
        print('UNSETTLED_METERS_KEEP_FULL_HOLD',flush=True)


if __name__=='__main__':
    try:
        report()
    except Exception as e:
        raise SystemExit('OBSERVATION_UNVERIFIED '+type(e).__name__) from None
