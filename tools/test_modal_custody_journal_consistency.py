"""Regression tests for inconsistent durable records; no SDK or network calls."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from modal_durable_custody import run, record, boot, INSPECTION
from modal_sdk_custody_policy import APP, APP_ID, ENV, SANDBOX, MANAGEMENT, UNCERTAINTY, READY_ALLOWANCE


class JournalConsistencyTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.intent = {'name': 'offline-' + '0'*32, 'app': APP, 'app_id': APP_ID, 'environment': ENV}
        record(self.root/'intent.json', self.intent)
        record(self.root/'plan.json', {'intent': self.intent, 'mode': 'success', 'boot': boot(),
                                      'work_end': -22, 'termination_end': -10, 'end': 0})
        self.attempt('create_readiness', None)

    def attempt(self, phase, known):
        record(self.root/(phase+'-attempt.json'), {'intent': self.intent, 'known_id': known})

    def receipt(self, phase, **overrides):
        value = {'phase': phase, 'id': SANDBOX, 'terminal': phase != 'create_readiness',
                 'error': None, 'trace': [], 'observed_plus_allowances': UNCERTAINTY+READY_ALLOWANCE+100}
        value.update(overrides)
        record(self.root/(phase+'-result.json'), value)

    def cleanup_id(self):
        record(self.root/'cleanup-id.json', {'id': SANDBOX, 'name': self.intent['name']})

    def reject(self):
        with patch('modal_durable_custody.exchange') as exchange:
            with self.assertRaises(ValueError):
                run(Path('/unused'), self.root, 'success', resume=True)
            exchange.assert_not_called()

    def test_negative_receipt_rejected_before_cleanup(self):
        self.receipt('create_readiness', observed_plus_allowances=-1)
        self.reject()

    def test_overbudget_receipt_rejected_before_cleanup(self):
        self.receipt('create_readiness', observed_plus_allowances=MANAGEMENT+65536+1)
        self.reject()

    def test_cleanup_id_without_consumed_termination_rejected(self):
        self.cleanup_id()
        self.reject()

    def test_attempt_with_different_known_id_rejected(self):
        self.receipt('create_readiness')
        self.attempt('termination', 'sb-foreign')
        self.reject()

    def test_conflicting_reconciliation_receipt_rejected(self):
        self.receipt('create_readiness')
        self.attempt('termination', SANDBOX)
        self.cleanup_id()
        self.receipt('termination')
        self.attempt('reconciliation', SANDBOX)
        self.receipt('reconciliation', id='sb-foreign')
        self.reject()

    def test_valid_completed_journal_read_only(self):
        self.receipt('create_readiness')
        self.attempt('termination', SANDBOX)
        self.cleanup_id()
        self.receipt('termination')
        self.attempt('reconciliation', SANDBOX)
        self.receipt('reconciliation')
        before = {p.name: p.read_bytes() for p in self.root.glob('*.json')}
        with patch('modal_durable_custody.exchange') as exchange:
            result = run(Path('/unused'), self.root, 'success', resume=True)
            exchange.assert_not_called()
        self.assertTrue(result['fixture_terminal_evidence'])
        self.assertTrue(result['measurement_complete_for_exercised_phases'])
        self.assertEqual(result['known_observed_plus_allowances'], 3*(UNCERTAINTY+READY_ALLOWANCE+100))
        self.assertEqual(result['reservation'], INSPECTION)
        self.assertFalse(result['live_admitted'])
        self.assertEqual(before, {p.name:p.read_bytes() for p in self.root.glob('*.json')})
