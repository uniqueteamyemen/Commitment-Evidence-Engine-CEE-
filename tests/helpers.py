from __future__ import annotations
from datetime import datetime, timedelta, timezone
import hashlib
from cee.schema import (BlockerAttribution, CommitmentAuthenticity, EvidenceRecord,
 FrozenCommitment, NormalizedSignal, QuantityThreshold, ReviewState, seal_commitment)
UTC=timezone.utc
BASE=datetime(2026,1,1,tzinfo=UTC)
def digest(text:str)->str: return hashlib.sha256(text.encode()).hexdigest()
def make_evidence(evidence_id:str,*,recorded_at=None,review_state=ReviewState.ADMITTED):
 ts=recorded_at or BASE
 return EvidenceRecord(evidence_id=evidence_id,source_id=f"source:{evidence_id}",artifact_sha256=digest(f"bytes:{evidence_id}"),media_type="text/plain",locator={"kind":"line","line":1},recorded_at=ts,captured_at=ts,review_state=review_state,decision_id=f"review:{evidence_id}" if review_state!=ReviewState.PENDING else None)
def make_commitment(*,due_at=None,target=100,authenticity=CommitmentAuthenticity.VERIFIED,approved=True):
 source=make_evidence("ev-source")
 c=FrozenCommitment(commitment_id="com-demo-001",version_id="c0v-demo-001",speaker_id="entity:speaker",obligor_id="entity:obligor",statement_text="Deliver the agreed quantity within the defined scope.",source_evidence_id=source.evidence_id,source_artifact_sha256=source.artifact_sha256,source_locator={"kind":"page_paragraph","page":1,"paragraph":1},criterion=QuantityThreshold(target_quantity=target,unit_code="unit:item",scope_id="scope:site-a",interval_start=BASE,interval_end=BASE+timedelta(days=365)),due_at=due_at or BASE+timedelta(days=90),reviewer_id="user:reviewer",approval_id="approval:001",approved_at=BASE,recorded_at=BASE,approved=approved,authenticity=authenticity)
 return seal_commitment(c)
def make_signal(signal_id,signal_type,*,evidence_id,event_at,recorded_at=None,payload=None,review_state=ReviewState.ADMITTED,commitment_version_id="c0v-demo-001"):
 return NormalizedSignal(signal_id=signal_id,signal_type=signal_type,commitment_version_id=commitment_version_id,evidence_ids=(evidence_id,),event_at=event_at,recorded_at=recorded_at or event_at,review_state=review_state,payload=payload or {},review_decision_id=f"decision:{signal_id}" if review_state!=ReviewState.PENDING else None)
def quantity_payload(key,quantity): return {"execution_event_key":key,"quantity":quantity,"unit_code":"unit:item","scope_id":"scope:site-a"}
def started_payload(scope="scope:site-a"): return {"execution_event_key":"start:1","unit_code":"unit:item","scope_id":scope}
def blocker_payload(causal=False): return {"blocker_id":"blocker:001","scope_id":"scope:site-a","affected_interval_start":BASE,"affected_interval_end":BASE+timedelta(days=30),"attribution":"third_party","causal_link_verified":causal,"causal_review_id":"decision:block" if causal else None}
