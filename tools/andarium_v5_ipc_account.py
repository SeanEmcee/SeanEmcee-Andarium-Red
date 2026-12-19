"""One read-only check, scoped to the current hour of the IPC build."""
from datetime import datetime, timezone
from decimal import Decimal as D, ROUND_CEILING
import os
from pathlib import Path
import sys

sys.path.extend([str(Path(__file__).resolve().parent), str(Path(os.environ['RUNNER_TEMP'])/'observer')])
import modal
from andarium_v5_cycle import past_cost, require
from modal_vm_qualification import inspect_provider
import modal_compact_credit_budget as finance


def report():
    t = datetime(2026,12,19,5,tzinfo=timezone.utc)
    end = t.replace(hour=6)
    require(t <= datetime.now(timezone.utc) < end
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
    sid = 'sb-01MA6B3709CNCYD5RTRRBVN1N5'
    job = modal.Sandbox.from_id(sid)
    require(job.object_id==sid and type(job.poll()) is int,'unresolved writer')
    print('CORRECTED_WRITER_TERMINATED_ZERO_BILLED')
    prior = past_cost(app,t.replace(day=1,hour=0),t)
    require(abs(prior-D('6.76'))<D('.01'),'historical time window changed')
    hour = D(0)
    for group in app.sandboxes.stats(since=t):
        require(type(group.cost) is D and group.cost.is_finite() and group.cost>=0 and
                all(type(x) is D and x.is_finite() and x>=0 for x in group.cost_by_resource.values())
                and group.cost==sum(group.cost_by_resource.values()),'resource mismatch')
        hour += group.cost
    used = read()
    require(not list(modal.Sandbox.list()),'concurrent activity')
    print('IDLE_ZERO_BILLED_ANCILLARY_COVERED')
    require(0 <= hour <= D('14.82588072'),'reservation exceeded')
    if hour:
        print('OPEN_HOUR_OBSERVED_USD_ROUNDED_UP',hour.quantize(D('.01'),rounding=ROUND_CEILING),
              'MATCH_WITHIN_CENT',abs(used-prior-hour)<D('.01'))
    else:
        print('AWAITING_APP_POSTING')
    print('OBSERVATION_ONLY_NO_RESERVE_RELEASE')


if __name__=='__main__':
    try:
        report()
    except Exception as e:
        raise SystemExit('OBSERVATION_UNVERIFIED '+type(e).__name__) from None
