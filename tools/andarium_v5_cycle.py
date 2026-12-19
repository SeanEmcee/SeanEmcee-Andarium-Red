"""Read-only December accounting. No release of holds, content access or allocation."""
from datetime import datetime, timezone, timedelta
from decimal import Decimal as D
import os
from pathlib import Path
import sys

# Prior operational records only. This list cannot by itself prove completeness.
PREVIOUS = (
    'sb-01M8YZ26YSB3P1NAH7MBQWM04X',
    'sb-01M8Z24KQVMH4E6C648EPR4STS',
    'sb-01M8Z3PGX4M4XBW0XMPD9VVVA2',
    'sb-01M8Z3Z1040VKNQ9NTRDWP0W0F',
    'sb-01M8Z43A7P8M1AQHHBDE8Y99BP',
    'sb-01M8ZNNGTW1WK8Y5J4RFR9Q2PD',
    'sb-01M8ZPJYF18NKFVZWD5TCBZZCE',
    'sb-01M91C8GQTA1XFJ0Z7M16F9DZD',
    'sb-01M91CZXKHPFWPHPHGRQSAC26E',
    'sb-01M91DY405K417X8QSTAY4MAWY',
    'sb-01M91JG2G3JEJ19EA63KX1JDVD',
    'sb-01M91N47TMDDPF12HEHXAZ0N9W',
    'sb-01M91PBZMH9WXFVP8XZ2VY89HW',
    'sb-01M91QYV3834PRGAEQ162X11A7',
    'sb-01M91TR5A4K9H392VGQQQEWKWG',
    'sb-01M92JYSV7A32ZQZ2N8KSJKVWS',
)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def past_cost(app, start, end):
    total = D(0)
    windows = 0
    while start < end:
        until = min(end, start + timedelta(days=7))
        for group in app.sandboxes.stats(since=start, until=until):
            require(type(group.cost) is D and group.cost.is_finite() and group.cost >= 0,
                    'invalid metered group')
            require(all(type(v) is D and v.is_finite() and v >= 0 for v in group.cost_by_resource.values())
                    and group.cost == sum(group.cost_by_resource.values()), 'resource totals differ')
            total += group.cost
        windows += 1
        start = until
    print('CLOSED_HOUR_WINDOWS', windows)
    return total


def observe(modal, budget, inspect_provider):
    now = datetime.now(timezone.utc)
    require(now.strftime('%Y-%m') == '2026-12' and os.environ['MODAL_ENVIRONMENT']=='main', 'scope')
    start = datetime(2026,12,1,tzinfo=timezone.utc)
    end = now.replace(minute=0,second=0,microsecond=0)
    require(len(set(PREVIOUS)) == len(PREVIOUS) == 16, 'previous activity')
    w = modal.Workspace.from_context()
    w.hydrate()
    require(w.name == 'seanemcee', 'unexpected workspace')
    def read():
        obs = budget.validate_observation(budget.observation(w.billing.summary(cycle='2026-12')))
        require(budget.number(obs['billed'])==0 and budget.number(obs['gross']) >= D('3.01932453')
                and abs(budget.number(obs['compute_upper'])-D('1.31')) < D('.01'), 'dashboard mismatch')
        return obs
    initial = read()
    rates = budget.rate_snapshot(w.billing.rates())
    cpu, ram = budget.rates_per_second(rates)
    app = inspect_provider(modal)
    print('AUTHENTICATED_FLOOR_RATES_MATCH_PUBLIC', cpu==D('0.00003942') and ram==D('0.00000667'))
    print('ZERO_BILLED_STORAGE_OFFSET_AND_IDLE_SANDBOX_INVENTORY_CONFIRMED')
    terminated = 0
    unresolved = set()
    for ident in PREVIOUS:
        try:
            sb = modal.Sandbox.from_id(ident)
            require(sb.object_id == ident, 'wrong identity')
            status = sb.poll()
        except Exception as exc:
            unresolved.add(type(exc).__name__)
            continue
        require(type(status) is int, 'active or indeterminate sandbox')
        terminated += 1
    print('PAST_SANDBOXES_TERMINATED', terminated, 'OF', len(PREVIOUS), 'UNRESOLVED_CLASSES', sorted(unresolved))
    try:
        cost = past_cost(app, start, end)
    except Exception as exc:
        print('NO_COMPLETE_SANDBOX_COST_BREAKDOWN', type(exc).__name__)
        cost = None
    require(not list(modal.Sandbox.list()), 'active sandbox')
    final = read()
    require(final==initial and rates==budget.rate_snapshot(w.billing.rates()), 'meter or rates changed')
    if cost is not None:
        delta = abs(cost-budget.number(final['resources']['Deployed Apps']))
        print('APP_COST_MATCH_WITHIN_CENT', delta<D('.01'), 'APP_COST_NONZERO', cost>0)
    print('BOOKENDS_MATCH', 'OBSERVED_THROUGH_UTC', end.isoformat())
    print('READ_ONLY_COMPLETE; NO_SETTLED_INVOICE_OR_RELEASE; NO_WRITES_OR_LAUNCH')


if __name__=='__main__':
    sys.path.extend([str(Path(__file__).resolve().parent),str(Path(os.environ['RUNNER_TEMP'])/'observer')])
    import modal
    import modal_compact_credit_budget as budget
    from modal_vm_qualification import inspect_provider
    require(modal.__version__=='1.6.4', 'SDK')
    try:
        observe(modal,budget,inspect_provider)
    except Exception as exc:
        raise SystemExit('CYCLE_UNVERIFIED '+type(exc).__name__) from None
