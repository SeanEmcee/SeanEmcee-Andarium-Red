import os
import time
import unittest
from modal_namespace_observer import NamespaceProbe, ObservationError, sample, delta
from modal_volume_inspection_contract import PHASES, INSPECTION, live_admission


def probe(**kw):
    caps = dict.fromkeys(PHASES, 4096)
    caps.update(kw.pop('caps', {}))
    return NamespaceProbe(caps, dict.fromkeys(PHASES, 512), **kw)


class NamespaceTests(unittest.TestCase):
    def test_external_eight_phase_observation(self):
        with probe() as p:
            self.assertNotEqual(p.baseline[0][0], os.stat('/proc/self/ns/net').st_ino)
            for phase in PHASES:
                self.assertGreaterEqual(p.phase(phase), 512)
            self.assertFalse(p.failed)
            self.assertEqual(len(p.measured), 8)
        self.assertEqual(p.process.returncode, -9)

    def test_worker_cannot_fork_or_change_namespace(self):
        with probe() as p:
            self.assertEqual(p.phase('authentication', b'P'), 0)
            self.assertEqual(sample(p.process.pid)[0], p.baseline[0])

    def test_overrun_preserves_cleanup_and_no_retry(self):
        with probe() as p:
            with self.assertRaises(ObservationError):
                p.phase('authentication', b'B')
            self.assertGreater(p.measured['authentication'], 4096)
            with self.assertRaises(ObservationError):
                p.phase('authentication')
            self.assertGreaterEqual(p.phase('termination'), 512)
            self.assertGreaterEqual(p.phase('reconciliation'), 512)
            self.assertTrue(p.failed)

    def test_stalled_worker_killed_by_external_deadline(self):
        with probe(seconds=2, cleanup_seconds=1, reconciliation_seconds=.4) as p:
            with self.assertRaises(TimeoutError):
                p.phase('authentication', b'S')
            self.assertEqual(p.process.returncode, -9)
            self.assertLess(time.monotonic(), p.end)
            self.assertTrue(p.failed)

    def test_reject_host_namespace_and_counter_reset(self):
        with self.assertRaises(ObservationError): sample(os.getpid())
        with self.assertRaises(ObservationError): delta(((1,'x'),(10,10)),((1,'x'),(9,20)))
        with self.assertRaises(ObservationError): delta(((1,'x'),(10,10)),((2,'x'),(20,20)))

    def test_reservation_and_gate_unchanged(self):
        with self.assertRaises(ObservationError): probe(caps={'authentication':INSPECTION})
        with self.assertRaises(ValueError): live_admission()

if __name__ == '__main__': unittest.main(verbosity=2)
