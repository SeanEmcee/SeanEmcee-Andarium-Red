import unittest
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import patch

import andarium_v5_preparation as profile
import modal_compact_launcher as launch
from test_modal_compact_credit_budget import RATES, summary
from modal_compact_credit_budget import observation, compute_reserve, enforce


class Preparation(unittest.TestCase):
    def test_two_reservations(self):
        obs = observation(summary(D('.14')))
        with self.assertRaises(ValueError):
            enforce(obs, obs, compute_reserve(RATES), prospective=True)
        self.assertEqual(profile.compare(obs, obs, RATES), D('29.93323840'))
        with self.assertRaises(ValueError):
            profile.compare(obs, observation(summary(D('.21'))), RATES)
        with self.assertRaises(ValueError):
            profile.compare(obs, obs, RATES | {'cpu_hour_cost_sandbox': D('.25')})

    def test_full_funding_boundary(self):
        obs = observation(summary(D('.20676160')))
        self.assertEqual(profile.compare(obs, obs, RATES), D('30'))
        with self.assertRaises(ValueError):
            profile.compare(obs, observation(summary(D('.20676161'))), RATES)

    def test_launch_bound(self):
        tx = SimpleNamespace(deadline=1600, duration=1600)
        with patch.object(launch, 'remaining', side_effect=lambda end: end), patch('modal_compact_runtime.remaining', side_effect=lambda end: end):
            self.assertEqual(launch.validate_time(tx), 1080)
            tx.deadline = 1230
            self.assertEqual(launch.validate_time(tx), 1020)
            tx.deadline -= 1
            with self.assertRaises(ValueError):
                launch.validate_time(tx)
        for seconds in (True, 1080.0, 1081, 1019, 1200):
            with self.assertRaises(ValueError):
                profile.limits(seconds)
        self.assertEqual(profile.limits(1080), dict(cpu=(8,8), memory=(65536,65536),
                        timeout=1080, block_network=True, runtime='vm', secrets=[]))


if __name__ == '__main__':
    unittest.main()
