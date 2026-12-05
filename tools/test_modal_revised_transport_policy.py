import socket
import struct
import threading
import unittest
from decimal import Decimal as D
from unittest.mock import patch

from modal_revised_transport_policy import (
    OfflineRevisedPolicy, PolicyError, loopback_sample, observed_delta,
)
from modal_volume_inspection_contract import (
    PHASES, RECEIPT, INSPECTION, CHECKPOINT_STORAGE, CHECKPOINT_EGRESS,
    live_admission,
)


def config():
    return dict(app_caps={p: 4*RECEIPT if p == 'receipt' else 64 for p in PHASES},
                management_caps=dict.fromkeys(PHASES, 65536),
                uncertainty=dict.fromkeys(PHASES, 1024),
                capacity=dict(storage_used=156873680487, egress_used=10737419,
                              outstanding_storage=0, outstanding_egress=0,
                              checkpoint_storage=CHECKPOINT_STORAGE, checkpoint_egress=CHECKPOINT_EGRESS),
                financial=dict(gross=D('3.01932453'), compute_upper=D('1.17'), uncertainty=D('.02'),
                               billed=D(0), cpu_hour=D('.141912'), memory_gib_hour=D('.024012'),
                               egress_gib=D('.09'), other_upper=D('.01')),
                seconds=5, cleanup_seconds=2, reconciliation_seconds=1)


def traffic(n):
    # Actual kernel loopback traffic. No external address or provider.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as rx, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as tx:
        rx.bind(('127.0.0.1', 0)); rx.settimeout(1)
        tx.sendto(b'x'*n, rx.getsockname())
        assert rx.recv(65536) == b'x'*n


def exchange(policy, phase, *, extra=0, reply=b'ok'):
    a, b = socket.socketpair()
    seen = []
    def peer():
        with b:
            b.settimeout(1)
            try:
                with b.makefile('rb') as stream:
                    hdr = stream.read(4)
                    if len(hdr) != 4:
                        return
                    seen.append(stream.read(struct.unpack('!I', hdr)[0]))
                    if extra:
                        traffic(extra)
                    b.sendall(struct.pack('!I', len(reply)) + reply)
            except OSError:
                pass
    t = threading.Thread(target=peer)
    t.start()
    try:
        return policy.exchange(phase, b'x', a), seen
    finally:
        a.close(); t.join(2)
        if t.is_alive():
            raise AssertionError('local peer did not stop')


class RevisedPolicyTests(unittest.TestCase):
    def test_kernel_measurement_of_real_loopback_traffic(self):
        before = loopback_sample(); traffic(2048); after = loopback_sample()
        self.assertGreaterEqual(observed_delta(before, after), 4096)

    def test_all_phases_combined_measurement_and_unchanged_lock(self):
        p = OfflineRevisedPolicy(**config())
        for phase in PHASES:
            self.assertEqual(exchange(p, phase, extra=256), (b'ok', [b'x']))
        r = p.report()
        self.assertTrue(r['local_policy_pass'])
        self.assertTrue(r['measurement_complete'])
        self.assertEqual(r['application']['total'], 88)
        self.assertTrue(all(v >= 512 for v in r['observed_management_bytes'].values()))
        self.assertEqual(r['measured_plus_uncertainty'], 88+sum(r['observed_management_bytes'].values())+8192)
        self.assertFalse(r['live_admitted']); self.assertFalse(r['provider_transport_verified'])
        self.assertFalse(r['physical_wire_verified']); self.assertFalse(r['management_hard_cap_verified'])
        self.assertFalse(r['provider_retry_verified']); self.assertFalse(r['remote_cleanup_verified'])
        with self.assertRaises(ValueError):
            live_admission()

    def test_gap_traffic_precheck_and_cleanup(self):
        c = config(); c['management_caps']['authentication'] = 1200
        p = OfflineRevisedPolicy(**c); traffic(2048)
        with self.assertRaises(PolicyError):
            exchange(p, 'authentication')
        self.assertEqual(p.report()['application']['total'], 0)
        self.assertGreaterEqual(p.report()['observed_management_bytes']['authentication'], 4096)
        with self.assertRaises(PolicyError):
            exchange(p, 'authentication')
        self.assertEqual(exchange(p, 'termination')[0], b'ok')
        self.assertEqual(exchange(p, 'reconciliation')[0], b'ok')
        self.assertFalse(p.report()['local_policy_pass'])

    def test_during_exchange_overrun_rejected_after_actual_io(self):
        c = config(); c['management_caps']['authentication'] = 1200
        p = OfflineRevisedPolicy(**c)
        with self.assertRaises(PolicyError):
            exchange(p, 'authentication', extra=2048)
        r = p.report()
        self.assertEqual(r['application']['total'], 11)
        self.assertGreaterEqual(r['observed_management_bytes']['authentication'], 4096)
        self.assertFalse(r['local_policy_pass'])
        self.assertEqual(exchange(p, 'termination')[0], b'ok')
        self.assertEqual(exchange(p, 'reconciliation')[0], b'ok')

    def test_cleanup_even_when_its_management_threshold_exceeded(self):
        c = config(); c['management_caps']['termination'] = 1200
        p = OfflineRevisedPolicy(**c)
        for phase in PHASES[:6]:
            exchange(p, phase)
        traffic(2048)
        with self.assertRaises(PolicyError):
            exchange(p, 'termination')
        self.assertEqual(p.report()['application']['states']['termination'], 'LOCAL_EXCHANGE_COMPLETE')
        self.assertEqual(exchange(p, 'reconciliation')[0], b'ok')
        self.assertFalse(p.report()['local_policy_pass'])

    def test_observer_missing_fail_closed_but_cleanup_attempted(self):
        p = OfflineRevisedPolicy(**config())
        with patch('modal_revised_transport_policy.loopback_sample', side_effect=OSError('meter unavailable')):
            with self.assertRaises(OSError):
                exchange(p, 'authentication')
            with self.assertRaises(OSError):
                exchange(p, 'termination')
            with self.assertRaises(OSError):
                exchange(p, 'reconciliation')
        r = p.report()
        self.assertIsNone(r['observed_management_bytes']['termination'])
        self.assertIsNone(r['measured_plus_uncertainty'])
        self.assertFalse(r['measurement_complete'])
        self.assertEqual(r['application']['states']['termination'], 'LOCAL_EXCHANGE_COMPLETE')
        self.assertFalse(r['local_policy_pass'])

    def test_no_late_retry_after_receipt_failure(self):
        p = OfflineRevisedPolicy(**config())
        for phase in PHASES[:5]:
            exchange(p, phase)
        with self.assertRaises(ValueError):
            exchange(p, 'receipt', reply=b'x'*(RECEIPT+1))
        self.assertEqual(exchange(p, 'termination')[0], b'ok')
        self.assertEqual(exchange(p, 'reconciliation')[0], b'ok')
        self.assertFalse(p.report()['local_policy_pass'])

    def test_counter_reset_and_namespace_change(self):
        before = ((1, 1), 10, 10)
        for after in (((1, 1), 9, 20), ((2, 1), 20, 20)):
            with self.assertRaises(PolicyError):
                observed_delta(before, after)

    def test_combined_limit_and_uncertainty_fail_closed(self):
        for mode in ('total', 'uncertainty', 'missing'):
            c = config()
            if mode == 'total': c['management_caps']['execution'] = INSPECTION
            if mode == 'uncertainty': c['uncertainty']['termination'] = 0
            if mode == 'missing': del c['management_caps']['reconciliation']
            with self.assertRaises(ValueError): OfflineRevisedPolicy(**c)

    def test_preserved_capacity_and_financial_screens(self):
        for mode in ('storage', 'egress', 'reserve', 'billed', 'expense'):
            c = config()
            if mode == 'storage': c['capacity']['storage_used'] = 150*1024**3
            if mode == 'egress': c['capacity']['egress_used'] = 1024**3
            if mode == 'reserve': c['capacity']['checkpoint_egress'] -= 1
            if mode == 'billed': c['financial']['billed'] = D('.01')
            if mode == 'expense': c['financial']['other_upper'] = D('3')
            with self.assertRaises(ValueError): OfflineRevisedPolicy(**c)


if __name__ == '__main__':
    unittest.main(verbosity=2)
