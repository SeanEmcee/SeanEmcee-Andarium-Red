import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from modal_durable_custody import run, INSPECTION, record, read

SITE = Path(os.environ['ANDARIUM_VERIFIED_SDK_SITE']).resolve()
SOURCE = Path(__file__).with_name('modal_durable_custody.py')


class DurableTests(unittest.TestCase):
    def test_actual_parent_kill_then_cleanup_only(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)/'run'
            parent = subprocess.Popen([sys.executable,'-B',str(SOURCE),'new',str(SITE),str(root),'lost'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                end = time.monotonic()+10
                while not (root/'fixture-allocation.json').exists() and time.monotonic()<end:
                    time.sleep(.01)
                self.assertTrue((root/'fixture-allocation.json').exists())
                os.kill(parent.pid,signal.SIGKILL); self.assertEqual(parent.wait(timeout=2),-9)
                original = (root/'create_readiness-attempt.json').read_bytes()
                plan = (root/'plan.json').read_bytes()
                # Wait only for local inherited lock release, not a provider retry.
                end = time.monotonic()+3
                while True:
                    try: r = run(SITE,root,'lost',resume=True); break
                    except BlockingIOError:
                        if time.monotonic()>=end: raise
                        time.sleep(.01)
                self.assertTrue(r['fixture_terminal_evidence'],r)
                self.assertFalse(r['measurement_complete_for_exercised_phases'])
                self.assertFalse(r['live_admitted']); self.assertEqual(r['reservation'],INSPECTION)
                self.assertEqual((root/'create_readiness-attempt.json').read_bytes(),original)
                self.assertEqual((root/'plan.json').read_bytes(),plan)
                self.assertEqual(read(root/'cleanup-id.json')['id'],read(root/'fixture-termination.json')['id'])
                previous = {p.name:p.read_bytes() for p in root.glob('*-attempt.json')}
                self.assertEqual(run(SITE,root,'lost',resume=True),r)
                self.assertEqual({p.name:p.read_bytes() for p in root.glob('*-attempt.json')},previous)
                print('PARENT_CRASH_RESULT',json.dumps(r,sort_keys=True),flush=True)
            finally:
                if parent.poll() is None: parent.kill(); parent.wait()

    def test_missing_consumed_creation_is_not_recreated(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); record(root/'intent.json',{'name':'offline-'+'0'*32,'app':'offline-custody-fixture','app_id':'ap-0000000000000000000000','environment':'offline'})
            from modal_durable_custody import boot
            record(root/'plan.json',{'intent':read(root/'intent.json'),'mode':'lost','boot':boot(),'work_end':-22,'termination_end':-10,'end':0})
            with self.assertRaisesRegex(ValueError,'no creation intent'): run(SITE,root,'lost',resume=True)
            self.assertFalse((root/'fixture-allocation.json').exists())

    def test_foreign_attempt_journal_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); intent={'name':'offline-'+'0'*32,'app':'offline-custody-fixture','app_id':'ap-0000000000000000000000','environment':'offline'}
            from modal_durable_custody import boot
            record(root/'intent.json',intent); record(root/'create_readiness-attempt.json',{'intent':dict(intent,name='offline-'+'1'*32),'known_id':None})
            record(root/'plan.json',{'intent':intent,'mode':'lost','boot':boot(),'work_end':-22,'termination_end':-10,'end':0})
            with self.assertRaisesRegex(ValueError,'identity drift'): run(SITE,root,'lost',resume=True)
            self.assertFalse((root/'termination-attempt.json').exists())

    def test_expired_deadline_not_renewed(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); intent={'name':'offline-'+'0'*32,'app':'offline-custody-fixture','app_id':'ap-0000000000000000000000','environment':'offline'}
            from modal_durable_custody import boot
            record(root/'intent.json',intent); record(root/'create_readiness-attempt.json',{'intent':intent,'known_id':None})
            record(root/'plan.json',{'intent':intent,'mode':'lost','boot':boot(),'work_end':-22,'termination_end':-10,'end':0})
            r=run(SITE,root,'lost',resume=True)
            self.assertEqual(len(r['errors']),2); self.assertFalse(r['fixture_terminal_evidence'])
            self.assertFalse((root/'termination-attempt.json').exists()); self.assertFalse((root/'reconciliation-attempt.json').exists())

if __name__=='__main__': unittest.main(verbosity=2)
