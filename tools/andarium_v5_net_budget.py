"""Read-only cost checks for a future V5 build. No allocation or authorization."""
from decimal import Decimal as D, ROUND_CEILING

from andarium_v5_cycle import past_cost, require
import modal_compact_credit_budget as billing

CYCLE = D('11.30305528')
PEAK = D('11.63')
LIMIT = D('11.38')
CPU = 14
MEMORY_GIB = 64
# Keep all previous holds, even on a downward meter correction.
CREDIT_FLOOR = D('20.80') - D('.82') - D('.44') - D('1.44') - D('.03')


def reconcile(app, start, noon, prior, upper):
    """Verify the combined hour once. The earlier app delta is already reserved."""
    stop = noon.replace(hour=13)
    hour = past_cost(app, noon, stop)
    total = past_cost(app, start, stop)
    require(prior == D('9.97639172') and hour == D('1.32666356') and
            prior + hour == total == CYCLE, 'closed hour changed')
    for row in app.sandboxes.stats(since=stop):
        require(type(row.cost) is D and row.cost == 0 and
                all(type(v) is D and v == 0 for v in row.cost_by_resource.values()),
                'unaccounted activity')
    before = prior + D('0.21941894')
    require(before == D('10.19581066') and CYCLE <= upper <= PEAK, 'workspace drift')
    first = (D('10.46') - D('10.02406564')).quantize(D('.01'), rounding=ROUND_CEILING)
    increment = hour - D('0.21941894')
    debit = max(increment, upper-before, PEAK-before).quantize(D('.01'), rounding=ROUND_CEILING)
    require(increment == total-before == D('1.10724462') and first == D('.44') and
            debit == D('1.44') and D('13.26')-first-debit == LIMIT, 'project ceiling')
    return debit


def limits(obs, rates):
    billing.validate_observation(obs)
    cpu, mem = billing.rates_per_second(rates)
    require(cpu == D('0.00003942') and mem == D('0.00000667'), 'rate change')
    rate = CPU*cpu + MEMORY_GIB*mem
    gross, used, error = [billing.number(obs[k]) for k in ('gross','compute_upper','uncertainty')]
    deployed = billing.number(obs['resources']['Deployed Apps'])
    require(CYCLE <= deployed <= used <= PEAK and billing.number(obs['billed']) == 0 and
            abs(used + billing.number(obs['adjustments']['Credits'])) <= D('0.02'), 'credit mismatch')
    daily = max(D('0.09'), rates['volume_storage_gib_month_cost'])*150 / 28
    gross += PEAK - deployed
    available = min(LIMIT-D('.12'), D(30)-gross-2*daily, CREDIT_FLOOR, D(30)-PEAK)-error
    seconds = min(12600, int(available / rate)-390)
    reserve = (seconds+390)*rate + error
    require(9000 <= seconds <= 12600 and reserve+D('.12') <= LIMIT and
            gross+2*daily+reserve <= 30 and PEAK+reserve <= 30 and reserve <= CREDIT_FLOOR,
            'uncovered exposure')
    return seconds, rate, reserve
