"""Persistent, non-executing direct B2B request and review workflow."""
from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models import Application, Merchant, MpesaDirectB2BRequest
from services.audit import write_audit
from services.mpesa_direct_b2b_preview import preview_direct_b2b
from services.mpesa_pass_through_lifecycle import TransactionError

REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}")
KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{7,79}")


def _ref(value: str) -> str:
    if not isinstance(value, str) or not REF.fullmatch(value.strip()):
        raise TransactionError("Valid business or evidence reference required")
    return value.strip().upper()


def _scope(db: Session, company_id: str, application_id: str, *, lock: bool = False):
    # Serializes concurrent submissions for the same business across apps.
    merchant_query = select(Merchant).where(Merchant.id == company_id)
    company = db.scalar(merchant_query.with_for_update() if lock else merchant_query)
    app = db.get(Application, application_id)
    if company is None or app is None or app.merchant_id != company_id or app.environment not in ("test", "live"):
        raise TransactionError("Application outside company scope")
    return "sandbox" if app.environment == "test" else "production"


def _snapshot_identity(preview: dict):
    sender, recipient = preview["sender"], preview["recipient"]
    master = sender if sender["role"] == "master" else recipient
    return master["merchant_id"], sender["shortcode"], recipient["shortcode"]


def serialize_request(row: MpesaDirectB2BRequest) -> dict:
    return {
        "id": row.id, "company_id": row.company_id, "application_id": row.application_id,
        "master_id": row.master_id, "environment": row.environment, "currency": row.currency,
        "direction": row.direction, "purpose": row.purpose, "amount_minor": row.amount_minor,
        "source_reference": row.source_reference, "sender_shortcode": row.sender_shortcode,
        "recipient_shortcode": row.recipient_shortcode, "status": row.status,
        "requested_by": row.requested_by, "reviewed_by": row.reviewed_by,
        "review_reference": row.review_reference, "created_at": row.created_at.isoformat(),
        "reviewed_at": row.reviewed_at.isoformat() if row.reviewed_at else None,
        "request_snapshot": row.request_snapshot, "review_snapshot": row.review_snapshot,
        "fee_payable_verified": False, "funding_available_verified": False,
        "live_execution_authorized": False, "money_moved": False,
    }


def create_request(db: Session, *, company_id: str, application_id: str, actor_id: str,
                   direction: str, purpose: str, amount_minor: int, source_reference: str,
                   idempotency_key: str) -> MpesaDirectB2BRequest:
    environment = _scope(db, company_id, application_id, lock=True)
    source_reference = _ref(source_reference)
    if not isinstance(idempotency_key, str) or not KEY.fullmatch(idempotency_key):
        raise TransactionError("Valid idempotency key required")
    existing = db.scalar(select(MpesaDirectB2BRequest).where(
        MpesaDirectB2BRequest.company_id == company_id,
        MpesaDirectB2BRequest.application_id == application_id,
        MpesaDirectB2BRequest.idempotency_key == idempotency_key,
    ))
    if existing:
        if (existing.direction, existing.purpose, existing.amount_minor, existing.source_reference) != (
            direction, purpose, amount_minor, source_reference,
        ):
            raise TransactionError("Idempotency key already used for a different request")
        return existing
    duplicate = db.scalar(select(MpesaDirectB2BRequest.id).where(
        MpesaDirectB2BRequest.company_id == company_id,
        MpesaDirectB2BRequest.environment == environment,
        MpesaDirectB2BRequest.purpose == purpose,
        MpesaDirectB2BRequest.source_reference == source_reference,
    ))
    if duplicate:
        raise TransactionError("Business reference already recorded in this environment")
    proposed = preview_direct_b2b(db, company_id=company_id, application_id=application_id,
                                  direction=direction, purpose=purpose, amount_minor=amount_minor)
    master_id, sender_shortcode, recipient_shortcode = _snapshot_identity(proposed)
    if not sender_shortcode or not recipient_shortcode or sender_shortcode == recipient_shortcode:
        raise TransactionError("Distinct configured sender and recipient shortcodes required to save request")
    row = MpesaDirectB2BRequest(
        company_id=company_id, application_id=application_id, master_id=master_id,
        environment=environment, currency="LSL", direction=direction, purpose=purpose,
        amount_minor=amount_minor, source_reference=source_reference, idempotency_key=idempotency_key,
        sender_shortcode=sender_shortcode, recipient_shortcode=recipient_shortcode,
        request_snapshot=proposed, status="pending_review", requested_by=actor_id,
    )
    db.add(row)
    db.flush()
    write_audit(db, actor_type="user", actor_id=actor_id, action="mpesa_direct_b2b.requested",
                resource_type="mpesa_direct_b2b_request", resource_id=row.id, merchant_id=company_id,
                metadata={"application_id": application_id, "environment": environment, "purpose": purpose})
    return row


def list_requests(db: Session, *, company_id: str, application_id: str, limit: int = 100):
    _scope(db, company_id, application_id)
    return db.scalars(select(MpesaDirectB2BRequest).where(
        MpesaDirectB2BRequest.company_id == company_id,
        MpesaDirectB2BRequest.application_id == application_id,
    ).order_by(MpesaDirectB2BRequest.created_at.desc(), MpesaDirectB2BRequest.id).limit(limit)).all()


def review_request(db: Session, *, company_id: str, application_id: str, request_id: str,
                   actor_id: str, approve: bool, evidence_reference: str) -> MpesaDirectB2BRequest | None:
    _scope(db, company_id, application_id, lock=True)
    evidence_reference = _ref(evidence_reference)
    row = db.scalar(select(MpesaDirectB2BRequest).where(
        MpesaDirectB2BRequest.company_id == company_id,
        MpesaDirectB2BRequest.application_id == application_id,
        MpesaDirectB2BRequest.id == request_id,
    ).with_for_update())
    if row is None:
        return None
    if row.requested_by == actor_id:
        raise TransactionError("Independent reviewer required")
    desired = "approved_plan" if approve else "rejected"
    if row.status != "pending_review":
        if (row.status, row.reviewed_by, row.review_reference) == (desired, actor_id, evidence_reference):
            return row
        raise TransactionError("Request already reviewed")
    if approve:
        current = preview_direct_b2b(db, company_id=company_id, application_id=application_id,
                                     direction=row.direction, purpose=row.purpose, amount_minor=row.amount_minor)
        if not current["configuration_checks_passed"]:
            raise TransactionError("Outstanding configuration checks prevent plan approval")
        if current["environment"] != row.environment or _snapshot_identity(current) != (
            row.master_id, row.sender_shortcode, row.recipient_shortcode,
        ):
            raise TransactionError("Merchant identity changed; request cannot be approved")
        row.review_snapshot = current
    else:
        row.review_snapshot = {"decision": "rejected"}
    row.status = desired
    row.reviewed_by = actor_id
    row.review_reference = evidence_reference
    row.reviewed_at = datetime.now(timezone.utc)
    db.flush()
    write_audit(db, actor_type="user", actor_id=actor_id, action="mpesa_direct_b2b.reviewed",
                resource_type="mpesa_direct_b2b_request", resource_id=row.id, merchant_id=company_id,
                metadata={"application_id": application_id, "status": desired, "environment": row.environment})
    return row
