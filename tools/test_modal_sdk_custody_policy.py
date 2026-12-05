"""Integration tests against the verified installed SDK, not the live provider."""
import os
from pathlib import Path
import tempfile
import unittest

from modal_sdk_custody_policy import run, read, ACTIVE, INSPECTION
from modal_volume_inspection_contract import live_admission


class CustodyTests(unittest.TestCase):
    def scenario(self, mode, confirmed, terminal):
        with tempfile.TemporaryDirectory(prefix='offline-custody-') as d:
            root = Path(d)/'run'
            result = run(Path(os.environ['ANDARIUM_VERIFIED_SDK_SITE']).resolve(), root, mode)
            self.assertEqual(read(root/'intent.json'), read(root/'create-attempt.json'))
            self.assertFalse(result['live_admitted'])
            self.assertFalse(result['full_lifecycle_qualified'])
            self.assertFalse(result['remote_cleanup_verified'])
            self.assertEqual(result['reservation'], INSPECTION)
            self.assertLessEqual(result['partial_plus_allowances'], INSPECTION)
            self.assertEqual(result['fixture_cleanup_confirmed'], confirmed)
            self.assertEqual(result['fixture_terminal_evidence'], terminal)
            self.assertEqual((root/'fixture-termination.json').exists(), terminal)
            self.assertTrue((root/'fixture-allocation.json').exists())
            creation = result['results'][ACTIVE[0]]
            calls = [v for v in creation.get('trace',[]) if v[0]=='SandboxCreateV2']
            if mode != 'crash':
                self.assertEqual([v[1] for v in calls], [0] if mode=='success' else [0,1,2,3])
                self.assertEqual(len({v[2] for v in calls}),1)
                self.assertEqual(len(result['management_rx_tx']),3)
            else:
                self.assertIn('controller_error', creation)
                self.assertFalse(result['measurement_complete_for_exercised_phases'])
                self.assertNotIn(ACTIVE[0],result['management_rx_tx'])
            if terminal:
                self.assertEqual(read(root/'known-id.json'),read(root/'cleanup-id.json'))
                self.assertEqual(read(root/'known-id.json')['id'],read(root/'fixture-termination.json')['id'])
            if mode != 'success' and terminal:
                self.assertIn('SandboxGetFromNameV2',[v[0] for v in result['results']['termination']['trace']])
                self.assertIn('SandboxWaitV2',[v[0] for v in result['results']['reconciliation']['trace']])
            if not terminal:
                self.assertNotIn('SandboxTerminateV2',[v[0] for v in result['results']['termination']['trace']])
                self.assertFalse((root/'cleanup-id.json').exists())
            print('CUSTODY_RESULT', mode, result['management_rx_tx'], result['application_bytes'], result['partial_plus_allowances'], confirmed, terminal, flush=True)
            return result

    def test_acknowledged_creation(self): self.scenario('success',True,True)
    def test_lost_creation_response(self): self.scenario('lost',True,True)
    def test_missing_lookup_remains_unresolved(self): self.scenario('missing',False,False)
    def test_foreign_tag_never_terminated(self): self.scenario('foreign',False,False)
    def test_worker_crash_recovers_custody_but_measurement_unknown(self): self.scenario('crash',False,True)
    def test_original_live_gate(self):
        with self.assertRaises(ValueError): live_admission()
