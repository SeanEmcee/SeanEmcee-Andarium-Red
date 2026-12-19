"""One read-only check, compare the idle workspace to the 12 UTC hour of the a0cb31d build."""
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
    stop = t.replace(hour=13)
    require(stop <= datetime.now(timezone.utc) < end.replace(hour=20)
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
    sid = 'sb-01MA7380VB77GH4R3AXSZDG23W'
    job = modal.Sandbox.from_id(sid)
    require(job.object_id==sid and type(job.poll()) is int,'unresolved writer')
    sid = 'sb-01MA74ACZDVPCSGHXYWA3TKNWJ'
    job = modal.Sandbox.from_id(sid)
    require(job.object_id==sid and type(job.poll()) is int,'unresolved writer')
    print('BOTH_WRITERS_TERMINATED_ZERO_BILLED')
    def costs(label, start, finish):
        charged, parts = D(0), D(0)
        exact = True
        while start < finish:
            until = min(finish,start+timedelta(days=7))
            # The SDK accepts whole-hour boundaries. Leave the current
            # interval open as in the V5 IPC observer.
            args = {} if until > stop else {'until': until}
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
    hour,b = costs('CLOSED_HOUR',end,stop)
    current,c = costs('CYCLE',first,stop)
    later,exact = costs('LATER',stop,now)
    require(exact and not later,'new activity')
    midnight = stop.replace(hour=0)
    through = now.replace(minute=0,second=0,microsecond=0)
    today = ws.billing.report(start=midnight,end=through,resolution='h')
    rows = [r for r in today if r.interval_start==end]
    match = [r.cost for r in rows if r.object_id == sid]
    require(all(type(v) is D and v.is_finite() and v >= 0 for v in match),'bad price')
    print('BUILDER_COST',sum(match,D(0)) if match else 'UNAVAILABLE','ROWS',len(rows))
    # The reporting API can roll up Sandboxes under the app. Compare
    # the two scopes without emitting names, tags or unrelated object IDs.
    def breakdown(period, items):
        groups = dict(APP=D(0), WRITERS=D(0), VOLUME=D(0), OTHER=D(0))
        for row in items:
            require(type(row.cost) is D and row.cost.is_finite() and row.cost >= 0, 'invalid cost')
            group = ('APP' if row.object_id == app.app_id else
                     'WRITERS' if row.object_id in (sid,'sb-01MA7380VB77GH4R3AXSZDG23W') else
                     'VOLUME' if row.object_id.startswith('vo-') else 'OTHER')
            groups[group] += row.cost
        print('REPORT',period,*[f'{key}={value}' for key,value in groups.items()],flush=True)
    breakdown('HOUR',rows)
    # Use daily resolution for the earlier dates and one hourly
    # request for today. No partial intervals or per-day polling.
    reports = ws.billing.report(start=first,end=midnight,resolution='d') + today
    breakdown('TODAY',today)
    breakdown('CYCLE',reports)
    for day in range(1,through.day+1):
        subset = [row for row in reports if row.interval_start.day==day]
        if any(row.object_id != app.app_id and not row.object_id.startswith('vo-') for row in subset):
            breakdown('DAY_'+str(day),subset)
    used = read()
    require(not list(modal.Sandbox.list()),'concurrent activity')
    print('IDLE_ZERO_BILLED_ANCILLARY_COVERED','WORKSPACE_UPPER',used,flush=True)
    require(prior==D('9.97639172') and a,'unexpected prior total')
    # The previous attempt used part of the same UTC hour. Preserve the
    # entire USD 0.44 debit for it, even if the meter subsequently falls.
    before=D('10.19581066')
    increase=hour-D('0.21941894')
    require(prior+hour==current and current-before==increase and increase>0,'hour or cycle changed')
    exposure=max(increase,initial-before,used-before,sum(match,D(0)))
    require(increase==D('1.10724462') and current==D('11.30305528'),
            'open-hour app reading changed')
    settled=(b and c and abs(used-current)<D('.01') and used==initial and
             (not match or abs(sum(match,D(0))-increase)<D('.01')))
    exposure=max(exposure,D('11.63')-before)
    require(0 < exposure <= D('10.71594500'),'uncovered exposure')
    debit=exposure.quantize(D('.01'),rounding=ROUND_CEILING)
    print('APP_DELTA',increase,'WORKSPACE_DELTA',used-before,'UPPER_DEBIT',debit,
          'NOMINAL_BEFORE_HOLDS',D('12.82')-debit,flush=True)
    print('OBSERVATION_ONLY_NO_RESERVE_RELEASE',flush=True)
    if not settled:
        print('KEEP_HOLD_METERS_OR_PERIOD_UNSETTLED',flush=True)
    else:
        print('CLOSED_APP_AND_WORKSPACE_MATCH_WITHIN_CENT',flush=True)


if __name__=='__main__':
    try:
        report()
    except Exception as e:
        raise SystemExit('OBSERVATION_UNVERIFIED '+type(e).__name__) from None
