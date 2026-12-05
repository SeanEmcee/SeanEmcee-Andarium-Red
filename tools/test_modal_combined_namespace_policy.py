import socket
import struct
import threading
import unittest
from decimal import Decimal as D
from unittest.mock import patch

from modal_combined_namespace_policy import OfflineCombinedController, CombinedError, CONTROL_ALLOWANCE
from modal_volume_inspection_contract import (
    PHASES, RECEIPT, INSPECTION, CHECKPOINT_STORAGE, CHECKPOINT_EGRESS, live_admission,
)


def config():
    return dict(app_caps={p: 4*RECEIPT if p == 'receipt' else 64 for p in PHASES},
                management_caps=dict.fromkeys(PHASES, 4096), uncertainty=dict.fromkeys(PHASES, 512),
                capacity=dict(storage_used=156873680487, egress_used=10737419,
                              outstanding_storage=0, outstanding_egress=0,
                              checkpoint_storage=CHECKPOINT_STORAGE, checkpoint_egress=CHECKPOINT_EGRESS),
                financial=dict(gross=D('3.01932453'), compute_upper=D('1.17'), uncertainty=D('.02'),
                               billed=D(0), cpu_hour=D('.141912'), memory_gib_hour=D('.024012'),
                               egress_gib=D('.09'), other_upper=D('.01')),
                seconds=8, cleanup_seconds=4, reconciliation_seconds=2)


def exchange(c, phase, *, command=b'N', reply=b'ok'):
    a, b = socket.socketpair()
    def peer():
        with b:
            b.settimeout(2)
            try:
                with b.makefile('rb') as stream:
                    hdr = stream.read(4)
                    if len(hdr) != 4:
                        return
                    stream.read(struct.unpack('!I', hdr)[0])
                    b.sendall(struct.pack('!I', len(reply))+reply)
            except OSError:
                pass
    t = threading.Thread(target=peer)
    t.start()
    try:
        return c.exchange(phase, b'x', a, command=command)
    finally:
        a.close(); t.join(3)
        if t.is_alive():
            raise AssertionError('local peer not reaped')


class CombinedTests(unittest.TestCase):
    def test_real_combined_lifecycle_and_disjoint_worker_ownership(self):
        with OfflineCombinedController(**config()) as c:
            self.assertEqual(len({p.process.pid for p in c.probes.values()}), 3)
            for phase in PHASES:
                self.assertEqual(exchange(c, phase), b'ok')
            r = c.report()
            self.assertTrue(r['local_policy_pass'])
            self.assertEqual(r['application']['total'], 88)
            self.assertTrue(all(v >= 512 for v in r['observed_management_bytes'].values()))
            self.assertEqual(r['complete_plus_allowances'], 88+sum(r['observed_management_bytes'].values())+8*(512+CONTROL_ALLOWANCE))
            self.assertEqual(set(r['local_workers'].values()), {-9})
            self.assertFalse(r['live_admitted']); self.assertFalse(r['remote_cleanup_verified'])
            print('COMBINED_FIXTURE', r['observed_management_bytes'], r['complete_plus_allowances'])

    def test_work_timeout_does_not_destroy_cleanup_owners(self):
        cfg = config(); cfg.update(seconds=5, cleanup_seconds=3, reconciliation_seconds=1.4)
        with OfflineCombinedController(**cfg) as c:
            with self.assertRaises(TimeoutError): exchange(c, 'authentication', command=b'S')
            self.assertEqual(c.probes['work'].process.poll(), -9)
            self.assertIsNone(c.probes['termination'].process.poll())
            self.assertIsNone(c.probes['reconciliation'].process.poll())
            self.assertEqual(exchange(c, 'termination'), b'ok')
            self.assertEqual(exchange(c, 'reconciliation'), b'ok')
            r = c.report()
            self.assertIsNone(r['complete_plus_allowances']); self.assertFalse(r['local_policy_pass'])

    def test_management_overrun_stops_application_and_no_retry(self):
        with OfflineCombinedController(**config()) as c:
            with self.assertRaises(ValueError): exchange(c, 'authentication', command=b'B')
            self.assertEqual(c.report()['application']['total'], 0)
            self.assertGreater(c.report()['observed_management_bytes']['authentication'], 4096)
            with self.assertRaises(CombinedError): exchange(c, 'authentication')
            self.assertEqual(exchange(c, 'termination'), b'ok')
            self.assertEqual(exchange(c, 'reconciliation'), b'ok')
            self.assertFalse(c.report()['local_policy_pass'])

    def test_application_receipt_failure_preserves_cleanup(self):
        with OfflineCombinedController(**config()) as c:
            for phase in PHASES[:5]: exchange(c, phase)
            with self.assertRaises(ValueError): exchange(c, 'receipt', reply=b'x'*(RECEIPT+1))
            self.assertEqual(c.report()['application']['received']['receipt'], 4)
            self.assertEqual(exchange(c, 'termination'), b'ok')
            self.assertEqual(exchange(c, 'reconciliation'), b'ok')
            self.assertFalse(c.report()['local_policy_pass'])

    def test_termination_timeout_preserves_independent_reconciliation(self):
        cfg = config(); cfg.update(seconds=5, cleanup_seconds=3, reconciliation_seconds=1.4)
        with OfflineCombinedController(**cfg) as c:
            for phase in PHASES[:6]: exchange(c, phase)
            with self.assertRaises(TimeoutError): exchange(c, 'termination', command=b'S')
            self.assertEqual(c.probes['termination'].process.poll(), -9)
            self.assertEqual(exchange(c, 'reconciliation'), b'ok')
            self.assertFalse(c.report()['local_policy_pass'])

    def test_reject_aggregate_or_financial_violation_before_start(self):
        with patch('modal_combined_namespace_policy.NamespaceProbe') as launch:
            for mode in ('aggregate','financial','capacity','uncertainty'):
                cfg = config()
                if mode == 'aggregate': cfg['management_caps']['execution'] = INSPECTION
                elif mode == 'financial': cfg['financial']['billed'] = D('.01')
                elif mode == 'capacity': cfg['capacity']['checkpoint_egress'] -= 1
                else: cfg['uncertainty']['termination'] = 4096
                with self.assertRaises(ValueError): OfflineCombinedController(**cfg)
            launch.assert_not_called()
        with self.assertRaises(ValueError): live_admission()

if __name__ == '__main__': unittest.main(verbosity=2)
