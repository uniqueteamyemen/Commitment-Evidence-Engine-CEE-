from __future__ import annotations
import unittest
from datetime import datetime
from cee.schema import (NormalizedSignal,QuantityThreshold,ReviewState,SchemaValidationError,canonical_bytes,parse_timestamp)
from helpers import BASE,make_commitment,make_evidence
class SchemaTests(unittest.TestCase):
 def test_commitment_digest(self):
  from cee.schema import commitment_digest,validate_commitment
  c=make_commitment(); validate_commitment(c); self.assertEqual(c.content_sha256,commitment_digest(c))
 def test_naive_timestamp_rejected(self):
  with self.assertRaises(SchemaValidationError): parse_timestamp(datetime(2026,1,1),"as_of")
 def test_binary_float_rejected(self):
  with self.assertRaises(SchemaValidationError): canonical_bytes({"quantity":1.5})
 def test_positive_integer_quantity_required(self):
  with self.assertRaises(SchemaValidationError): QuantityThreshold(target_quantity=0,unit_code="unit:item",scope_id="scope:site-a",interval_start=BASE,interval_end=BASE.replace(year=2027))
 def test_metadata_deeply_immutable(self):
  c=make_commitment()
  with self.assertRaises(TypeError): c.source_locator["page"]=9
  ev=make_evidence("ev")
  with self.assertRaises(TypeError): ev.locator["line"]=9
 def test_pending_signal_need_not_have_decision_id(self):
  ev=make_evidence("ev")
  s=NormalizedSignal(signal_id="s",signal_type="execution_started",commitment_version_id="c0v-demo-001",evidence_ids=(ev.evidence_id,),event_at=BASE,recorded_at=BASE,review_state=ReviewState.PENDING,payload={})
  self.assertIsNone(s.review_decision_id)
if __name__=="__main__": unittest.main()
