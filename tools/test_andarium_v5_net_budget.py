"""Offline checks against the two December 19 builders sharing one billing hour."""
from datetime import datetime, timezone
from decimal import Decimal as D
from types import SimpleNamespace as NS
import unittest

import andarium_v5_net_budget as budget

START = datetime(2026,12,1,tzinfo=timezone.utc)
NOON = datetime(2026,12,19,12,tzinfo=timezone.utc)
RATES = {'cpu_hour_cost_sandbox':D('.14'), 'mem_gib_hour_cost_sandbox':D('.024'),
         'volume_storage_gib_month_cost':D('.09')}


def app(hour='1.32666356', later='0', drift='0'):
    def stats(since,until=None):
        if until and until < NOON:
            return []
        value = D(hour) if since == NOON else (budget.CYCLE if until else D(later))
        return [NS(cost=value,cost_by_resource={'cpu':value+D(drift)})]
    return NS(sandboxes=NS(stats=stats))


def observation(used=D('11.36886063'), volume=D('7.86425495'), billed=D(0)):
    return budget.billing.observation(NS(
        metered_cost=used+volume, billed_cost=billed,
        metered_cost_breakdown={'Deployed Apps':used,'LLM Tokens':D(0),
                                'Network Egress':D(0),'Volumes':volume},
        adjustments={'Credits':-used.quantize(D('.01')),'Free Storage':-volume,
                     'Network Egress Allowance':D(0),'Plan Cost':D(0),'Reservation Adjustment':D(0)}))


class Budget(unittest.TestCase):
    def test_shared_hour(self):
        args = (START, NOON, D('9.97639172'))
        for upper in (budget.CYCLE, D('11.37'), budget.PEAK):
            self.assertEqual(budget.reconcile(app(),*args,upper), D('1.44'))
        for changes in [dict(hour='1.32666355'), dict(later='.01'), dict(drift='.00000001')]:
            self.assertRaises(ValueError,budget.reconcile,app(**changes),*args,budget.PEAK)
        for upper in (budget.CYCLE-D('.00000001'), budget.PEAK+D('.00000001')):
            self.assertRaises(ValueError,budget.reconcile,app(),*args,upper)

    def test_coverage(self):
        seconds,rate,reserve = budget.limits(observation(), RATES)
        self.assertGreaterEqual(seconds,9000)
        self.assertEqual(reserve,rate*(seconds+390)+D('.02'))
        self.assertLessEqual(reserve+D('.12'),D('11.38'))
        self.assertLessEqual(reserve+D('19.23311558')+D('.26113937')+2*D('.09')*150/28,30)
        self.assertRaises(ValueError,observation,billed=D('.01'))
        self.assertRaises(ValueError,budget.limits,observation(volume=D('10')),RATES)
        self.assertRaises(ValueError,budget.limits,observation(used=D('11.64')),RATES)
        self.assertRaises(ValueError,budget.limits,observation(),RATES|{'cpu_hour_cost_sandbox':D('.15')})


if __name__ == '__main__':
    unittest.main()
