"""No network, creation, workflow activation or production credentials."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
import unittest

import andarium_v5_renewal as plan
import andarium_v5_pull as reader
from test_andarium_v5_net_budget import observation, RATES

RATES = dict(RATES, egress_gib_cost=D('.04'))
NOW = datetime(2027,1,1,1,tzinfo=timezone.utc)
TEST = dict(observed_utc='2027-01-01T00:55:00Z',remaining='30.00',spend_limit='0',
            usage_limit='30',billed='0',storage_upper_bytes=156873680487,
            egress_upper_bytes=10737419,cycle='2027-01',workspace='seanemcee')


class Renewal(unittest.TestCase):
    def test_locked_and_bounded(self):
        self.assertIsNone(plan.EVIDENCE)
        self.assertEqual(plan.PARENT,'')
        self.assertRaises(ValueError,plan.fresh)
        self.assertEqual(len(set(plan.HISTORY)),27)
        self.assertEqual(len(plan.compiler_bundle(Path(plan.HERE))[0]),29)
        self.assertEqual(plan.SECONDS-720,19080)
        self.assertEqual(plan.MAX_SECONDS-180,19080)
        self.assertIn('timeout-minutes: 355',(plan.HERE/'andarium_v5_renewal.yml.in').read_text())
        self.assertFalse((plan.HERE.parent/'.github/workflows/andarium-v5-android-renewal.yml').exists())

    def test_evidence(self):
        self.assertGreater(plan.review(TEST,NOW)['storage_unreserved_bytes'],0)
        for change in [dict(remaining='21.99'),dict(billed='.01'),dict(usage_limit='31'),
                       dict(spend_limit='.01'),dict(cycle='2026-12'),dict(storage_upper_bytes=150*1024**3),
                       dict(egress_upper_bytes=1024**3),dict(workspace='unknown')]:
            self.assertRaises(ValueError,plan.review,TEST|change,NOW)
        for shift in (-3600,1200,86400):
            self.assertRaises(ValueError,plan.review,TEST,NOW+timedelta(seconds=shift))

    def test_budget(self):
        fresh=observation(D(0),D('.03'))
        secs,rate,reserve=plan.limits(fresh,RATES)
        self.assertEqual(reserve,D('21.37294400'))
        self.assertEqual(rate*secs,D('20.94048'))
        self.assertRaises(ValueError,plan.limits,observation(),RATES)
        self.assertRaises(ValueError,plan.limits,observation(D(0),D('9')),RATES)
        self.assertRaises(ValueError,plan.limits,fresh,RATES|{'cpu_hour_cost_sandbox':D(1)})
        for elapsed in range(0,secs+1,60):
            plan.monitor_cost(observation(rate*elapsed,D('.13')),RATES,elapsed,reserve)
        self.assertRaises(ValueError,plan.monitor_cost,observation(D('21.50')),RATES,secs,reserve)
        self.assertRaises(ValueError,plan.monitor_cost,observation(D('1.00')),RATES,1,reserve)

    def test_ipa_cycle_and_credits(self):
        seen=[]
        def summary(*,cycle):
            seen.append(cycle)
            return NS(metered_cost=D('20.2'),billed_cost=D(0),
                metered_cost_breakdown={'Deployed Apps':D(20),'LLM Tokens':D(0),
                    'Network Egress':D(0),'Volumes':D('.2')},
                adjustments={'Credits':credit,'Free Storage':D('-.2'),'Plan Cost':D(0),
                    'Reservation Adjustment':D(0),'Network Egress Allowance':D(0)})
        ws=NS(billing=NS(summary=summary))
        with patch.object(reader,'datetime') as clock:
            clock.now.return_value=NOW
            credit=D(-20)
            reader.billing_check(ws,'2027-01')
            self.assertRaises(ValueError,reader.billing_check,ws,'2026-12')
            credit=D(-17)
            self.assertRaises(ValueError,reader.billing_check,ws,'2027-01')
        self.assertEqual(seen,['2027-01','2027-01'])


if __name__=='__main__':
    unittest.main()
