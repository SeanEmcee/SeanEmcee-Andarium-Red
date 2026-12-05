"""Focused arithmetic and fail-closed tests; no provider or SDK invocation."""
import unittest
from decimal import Decimal as D
import modal_volume_inspection_contract as c

CAP=dict(storage_used=156873680487,egress_used=10737419,outstanding_storage=0,
         outstanding_egress=0,checkpoint_storage=c.CHECKPOINT_STORAGE,
         checkpoint_egress=c.CHECKPOINT_EGRESS)
PHASE=dict.fromkeys(c.PHASES,c.MIB)
FIN=dict(gross=D('3.01932453'),compute_upper=D('1.17'),uncertainty=D('0.02'),
         billed=D(0),cpu_hour=D('0.141912'),memory_gib_hour=D('0.024012'),
         egress_gib=D('0.09'),other_upper=D('0.01'))

def life(p=PHASE,**kw):
    return c.lifecycle_screen(p,**(dict(receipt_bytes=c.RECEIPT,receipt_allowances=4,retries=0)|kw))

class Contract(unittest.TestCase):
    def test_preserved_capacity_and_distinct_boundaries(self):
        r=c.capacity_screen(**CAP)
        self.assertEqual(r['storage_unreserved_bytes'],1796774296)
        self.assertEqual(r['egress_unreserved_bytes'],22554868)
        self.assertEqual(r['mounted_archive_read_cap'],578169163)
        self.assertEqual(r['workspace_inspection_reserve'],c.INSPECTION)
        self.assertEqual(r['external_lifecycle_cap'],c.INSPECTION)
        self.assertFalse(r['live_admitted'])
    def test_checkpoint_reservation_never_released(self):
        for k in ('checkpoint_storage','checkpoint_egress'):
            with self.subTest(k=k),self.assertRaises(ValueError):c.capacity_screen(**(CAP|{k:CAP[k]-1}))
    def test_strict_ceiling_and_outstanding(self):
        for k,n in [('outstanding_storage',1796774297),('outstanding_egress',22554869)]:
            with self.subTest(k=k),self.assertRaises(ValueError):c.capacity_screen(**(CAP|{k:n}))
    def test_receipt_and_cleanup_separate(self):
        r=life();self.assertEqual(r['receipt_payload_reserved'],c.MIB)
        self.assertEqual(r['cleanup_reserved_bytes'],2*c.MIB)
        self.assertFalse(r['transport_enforced']);self.assertFalse(r['live_admitted'])
    def test_no_missing_or_zero_phase(self):
        for k in c.PHASES:
            with self.subTest(k=k),self.assertRaises(ValueError):life({x:v for x,v in PHASE.items() if x!=k})
            with self.subTest(k=k),self.assertRaises(ValueError):life(PHASE|{k:0})
    def test_total_boundary(self):
        p=PHASE|{'staging':25*c.MIB}
        self.assertEqual(life(p)['unassigned_bytes'],0)
        with self.assertRaises(ValueError):life(p|{'staging':25*c.MIB+1})
    def test_receipt_and_retry_rejection(self):
        for kwargs in (dict(retries=1),dict(retries=False),dict(receipt_allowances=1),dict(receipt_bytes=c.RECEIPT+1)):
            with self.subTest(kwargs=kwargs),self.assertRaises(ValueError):life(**kwargs)
        with self.assertRaises(ValueError):life(PHASE|{'receipt':c.MIB-1})
    def test_additive_financial(self):
        r=c.financial_screen(**FIN)
        self.assertEqual(D(r['compute_upper_usd']),D('0.015828'))
        self.assertEqual(D(r['additional_prospective_usd']),D('0.0444685'))
        self.assertEqual(D(r['compute_exposure_usd']),D('28.2344685'))
        self.assertFalse(r['authenticated']);self.assertFalse(r['live_admitted'])
    def test_financial_rejects_drift_and_overage(self):
        for k,v in [('gross',D('3')),('billed',D('.01')),('compute_upper',D('1.169')),('uncertainty',D('.019')),('other_upper',D('2')),('cpu_hour',D('NaN'))]:
            with self.subTest(k=k),self.assertRaises(ValueError):c.financial_screen(**(FIN|{k:v}))
    def test_known_sdk_never_admitted(self):
        self.assertIn('independent command-router retries',c.sdk_disposition('javascript','0.12.0',c.KNOWN_BLOCKED_JS))
        self.assertIn('independent command-router retries',c.sdk_disposition('javascript','unknown',c.KNOWN_BLOCKED_JS))
        self.assertTrue(c.sdk_disposition('javascript','future','other').startswith('blocked:'))
        self.assertTrue(c.sdk_disposition('python','1.6.4','other').startswith('blocked:'))
    def test_live_gate_unconditional(self):
        with self.assertRaises(ValueError):c.live_admission(lifecycle=life(),financial=c.financial_screen(**FIN),authorized=True)

if __name__=='__main__':unittest.main(verbosity=2)
