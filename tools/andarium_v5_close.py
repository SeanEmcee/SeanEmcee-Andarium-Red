"""One read-only check, scoped to the closed hour of the corrected build."""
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
    t = datetime(2026,12,19,4,tzinfo=timezone.utc)
    end = t.replace(hour=5)
    require(end <= datetime.now(timezone.utc) < end.replace(hour=6)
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
    sid = 'sb-01MA68DADMKEDM621P3K6J81RV'
    job = modal.Sandbox.from_id(sid)
    require(job.object_id==sid and type(job.poll()) is int,'unresolved writer')
    print('CORRECTED_WRITER_TERMINATED_ZERO_BILLED')
    prior = past_cost(app,t.replace(day=1,hour=0),t)
    hour = past_cost(app,t,end)
    total = past_cost(app,t.replace(day=1,hour=0),end)
    require(abs(prior-D('3.82'))<D('.01') and abs(total-prior-hour)<D('.01'),'prior charges')
    used = read()
    require(not list(modal.Sandbox.list()),'concurrent activity')
    print('IDLE_ZERO_BILLED_ANCILLARY_COVERED')
    require(0 < hour <= D('17.69671040'),'closed charge missing or exceeds reserve')
    amount = hour.quantize(D('.01'),rounding=ROUND_CEILING)
    print('CORRECTED_HOUR_USD_ROUNDED_UP',amount,
          'MATCH_WITHIN_CENT',abs(used-total)<D('.01'),
          'WITHIN_HELD_DIFFERENCE',abs(used-total)<=D('.12'))
    print('OBSERVATION_ONLY_NO_RESERVE_RELEASE')


if __name__=='__main__':
    try:
        report()
    except Exception as e:
        raise SystemExit('CLOSED_HOUR_UNVERIFIED '+type(e).__name__) from None
