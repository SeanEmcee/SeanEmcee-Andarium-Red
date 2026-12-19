"""Focused tests of the read-grant and dual-counter boundary. No network."""
import unittest
from unittest.mock import patch
import andarium_v5_recover as job


def frame(rx, tx=0, packets=0, index=2):
    return 1, {'eth0': (index, rx, tx, packets, 0)}


class Accounting(unittest.TestCase):
    def test_packet_charge_and_transport_lag(self):
        with patch.object(job, 'snapshot', side_effect=[frame(0), frame(5000, 80, 8)]):
            meter = job.Meter()
            with patch.object(meter, 'tcp_read', return_value=5300):
                meter.sample()
            self.assertEqual(meter.charged, 5300 + 80 + 8*128)

    def test_invalid_deltas(self):
        for bad in [frame(1), frame(50, index=3), frame(50+job.MAX_STEP+1)]:
            with patch.object(job, 'snapshot', side_effect=[frame(50), bad]):
                with self.assertRaises(job.project.Rejected):
                    job.Meter().sample()
        with patch.object(job, 'snapshot', return_value=frame(0)):
            meter = job.Meter()
            with patch.object(meter, 'tcp_read', return_value=job.MAX_LAG+1):
                with self.assertRaises(job.project.Rejected):
                    meter.sample()

    def test_admission_and_early_stop(self):
        with patch.object(job, 'snapshot', return_value=frame(0)):
            meter = job.Meter()
            meter.rx = job.CAP - job.UNCERTAINTY - job.PENDING - job.BODY_CAP - 256*job.MiB
            meter.sample(admission=True)
            meter.rx += 1
            with self.assertRaises(job.project.Rejected):
                meter.sample(admission=True)
            meter.rx = job.STOP
            with self.assertRaises(job.project.Rejected):
                meter.sample()


if __name__ == '__main__':
    unittest.main()
