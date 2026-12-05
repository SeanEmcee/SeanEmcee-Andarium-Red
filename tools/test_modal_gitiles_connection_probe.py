"""Actual isolated TCP traffic and independent observation; no public DNS."""
import time
import unittest
from unittest.mock import patch
from modal_gitiles_connection_probe import connect_numeric, probe, UNCERTAINTY


class ConnectionTests(unittest.TestCase):
    def test_tcp_controller_and_kernel_accounting(self):
        r = probe('exchange')
        self.assertEqual(r['state'], 'rejected')
        self.assertEqual(r['attempts'], 1)
        self.assertGreater(r['request']+r['response'], 0)
        self.assertGreater(r['loopback_rx'], r['request']+r['response'])
        self.assertEqual(r['observed_plus_allowance'], r['loopback_rx']+r['loopback_tx']+UNCERTAINTY)
        self.assertFalse(r['live_admitted'] or r['public_dns_qualified'] or r['physical_wire_qualified'])
        print('TCP_OBSERVATION', r, flush=True)

    def test_real_refusal_observed_without_fallback(self):
        r = probe('refused')
        self.assertEqual((r['state'], r['attempts']), ('refused', 1))
        self.assertEqual(r['request']+r['response'], 0)
        self.assertGreater(r['loopback_rx']+r['loopback_tx'], 0)
        print('TCP_REFUSAL_OBSERVATION', r, flush=True)

    def test_observed_budget_rejection(self):
        with self.assertRaisesRegex(ValueError, 'observed fixture allowance exceeded'):
            probe('exchange', observed_cap=UNCERTAINTY+1)

    def test_name_and_external_address_rejected_before_resolution(self):
        with patch('modal_gitiles_connection_probe.socket.getaddrinfo') as resolve:
            for addr in ('android.googlesource.com', '192.0.2.1', 'localhost', '::1'):
                with self.assertRaises(ValueError):
                    connect_numeric(addr, 443, time.monotonic()+1)
            resolve.assert_not_called()

    def test_expired_deadline_before_resolution(self):
        with patch('modal_gitiles_connection_probe.socket.getaddrinfo') as resolve:
            with self.assertRaises(TimeoutError):
                connect_numeric('127.0.0.1', 443, time.monotonic()-1)
            resolve.assert_not_called()
