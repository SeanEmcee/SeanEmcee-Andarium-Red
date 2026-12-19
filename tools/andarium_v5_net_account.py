"""One read-only check, compare the idle workspace to the 17 UTC hour of the 18121ed build."""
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
    t = datetime(2026,12,19,17,tzinfo=timezone.utc)
    end = t
    stop = t.replace(hour=18)
    require(end <= datetime.now(timezone.utc) < end.replace(hour=22)
            and modal.__version__=='1.6.4' and os.environ['MODAL_ENVIRONMENT']=='main','scope')
    ws = modal.Workspace.from_context()
    ws.hydrate()
    require(ws.name=='seanemcee','workspace')

    def read():
        obs = finance.validate_observation(finance.observation(ws.billing.summary(cycle='2026-12')))
        used = finance.number(obs['compute_upper'])
        require(finance.number(obs['gross']) <= 30 and used <= 30 and
                abs(used+finance.number(obs['adjustments']['Credits'])) <= D('.02'),'exposure')
        print('GROSS',obs['gross'],'DEPLOYED',finance.number(obs['resources']['Deployed Apps']),
              'CREDITS_APPLIED',-finance.number(obs['adjustments']['Credits']),
              'UPPER',used,flush=True)
        return used

    initial = read()
    app = inspect_provider(modal)
    sid = 'sb-01MA7NDDNYJB02YRMYM6ZKR214'
    job = modal.Sandbox.from_id(sid)
    require(job.object_id==sid and type(job.poll()) is int,'unresolved writer')
    print('VERIFIED_WRITER_TERMINATED_ZERO_BILLED')
    closed = False
    require(closed == (datetime.now(timezone.utc)>=stop), 'meter interval')
    def costs(label, start, finish):
        charged, parts = D(0), D(0)
        exact = True
        while start < finish:
            until = min(finish,start+timedelta(days=7))
            # The SDK accepts whole-hour boundaries. Leave the current
            # interval open as in the V5 IPC observer.
            args = {} if until > (stop if closed else end) else {'until': until}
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
    finish = stop if closed else now
    hour,b = costs('CLOSED_HOUR' if closed else 'OPEN_HOUR',end,finish)
    current,c = costs('CYCLE',first,finish)
    itemized = D(0)
    if closed:
        later,exact = costs('LATER',stop,now)
        require(exact and not later,'new activity')
        rows = ws.billing.report(start=end,end=stop,resolution='h')
        require(all(type(row.cost) is D and row.cost.is_finite() and row.cost >= 0
                    for row in rows),'invalid report')
        itemized = sum((row.cost for row in rows if row.object_id in (sid,app.app_id)),D(0))
        print('WORKSPACE_APP_INTERVAL',itemized,'ROW_COUNT',len(rows))
    used = read()
    require(not list(modal.Sandbox.list()),'concurrent activity')
    print('IDLE_ZERO_BILLED_ANCILLARY_COVERED','WORKSPACE_UPPER',used,flush=True)
    require(prior==D('11.30305528') and a,'unexpected prior total')
    require(abs(prior+hour-current)<D('.01') and hour>0,'hour or cycle changed')
    # Charge no less than the whole hour or the peak increase over the
    # lower app baseline, and preserve every prior hold independently.
    peak = max(D('12.68005933'), initial, used)
    exposure = max(hour,itemized,current-prior,peak-prior)
    require(0 < exposure <= D('9.54137728'),'uncovered exposure')
    debit=exposure.quantize(D('.01'),rounding=ROUND_CEILING)
    print('APP_DELTA',hour,'PEAK',peak,'UPPER_DEBIT',debit,
          'NOMINAL_BEFORE_HOLDS',D('11.38')-debit,flush=True)
    print('OBSERVATION_ONLY_NO_RESERVE_RELEASE',flush=True)
    if not (closed and b and c and current==prior+hour and initial==used and
            abs(used-current)<D('.01') and abs(hour-itemized)<D('.01')):
        print('KEEP_HOLD_METERS_OR_PERIOD_UNSETTLED',flush=True)


if __name__=='__main__':
    try:
        report()
    except Exception as e:
        raise SystemExit('OBSERVATION_UNVERIFIED '+type(e).__name__) from None
