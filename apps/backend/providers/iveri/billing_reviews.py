"""Internal review of offline billing previews; never invoice authority."""
from datetime import datetime, timezone
from uuid import UUID
from sqlalchemy import select
from database.models.iveri_billing import IVeriBillingPreview, IVeriBillingReview
from services.collection_drafts import _scope
from services.card_due_worker import lock_due_application
from .billing_previews import _validate, _canonical
from .commission_reporting import commission_statement


def _actor(value):
    try:
        parsed=UUID(value)
        if not parsed.int:
            raise ValueError()
        return str(parsed)
    except (TypeError,ValueError,AttributeError):
        raise ValueError("Invalid operator identity") from None


def _owned(db,merchant_id,application_id,preview_id):
    row=db.scalar(select(IVeriBillingPreview).where(
        IVeriBillingPreview.id==preview_id,
        IVeriBillingPreview.application_id.in_(_scope(merchant_id,application_id)))
        .with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise ValueError("Unavailable billing preview")
    _validate(row,merchant_id,application_id)
    return row


def _review(db,preview):
    row=db.get(IVeriBillingReview,preview.id,populate_existing=True)
    if row is not None and row.evidence_sha256!=preview.evidence_sha256:
        raise ValueError("Review evidence mismatch")
    return row


def _current_matches(db,merchant_id,application_id,preview):
    report=commission_statement(db,merchant_id=merchant_id,application_id=application_id,
        starts_on=preview.starts_on,ends_on=preview.ends_on)
    return _canonical(merchant_id,application_id,report)==preview.snapshot_json


def submit_review(db, *, merchant_id, application_id, preview_id, submitted_by):
    actor=_actor(submitted_by)
    lock_due_application(db,merchant_id=merchant_id,application_id=application_id)
    preview=_owned(db,merchant_id,application_id,preview_id)
    row=_review(db,preview)
    if row is not None:
        if row.submitted_by!=actor:
            raise ValueError("Existing review submission")
        return row
    row=IVeriBillingReview(preview_id=preview.id,evidence_sha256=preview.evidence_sha256,
        submitted_by=actor)
    db.add(row);db.flush()
    return row


def decide_review(db, *, merchant_id, application_id, preview_id, reviewed_by, expected_version, reason):
    actor=_actor(reviewed_by)
    if type(expected_version) is not int or expected_version!=0 or reason not in {
            "evidence_matched","history_changed","evidence_incomplete","other_discrepancy"}:
        raise ValueError("Invalid review terms")
    lock_due_application(db,merchant_id=merchant_id,application_id=application_id)
    preview=_owned(db,merchant_id,application_id,preview_id)
    row=_review(db,preview)
    if row is None or row.state!="submitted" or row.version!=expected_version or row.submitted_by==actor:
        raise ValueError("Independent review of submitted evidence required")
    if reason in {"evidence_matched","history_changed"}:
        matches=_current_matches(db,merchant_id,application_id,preview)
        if matches!=(reason=="evidence_matched"):
            raise ValueError("Review decision conflicts with current quotation history")
    row.state="reviewed" if reason=="evidence_matched" else "rejected"
    row.decision_reason=reason
    row.reviewed_by=actor
    row.reviewed_at=datetime.now(timezone.utc)
    row.version=1
    db.flush()
    return row


def review_payload(row):
    return {"preview_id":row.preview_id,"evidence_sha256":row.evidence_sha256,
        "state":row.state,"version":row.version,"decision_reason":row.decision_reason,
        "billable_minor":0,"recognized_revenue_minor":0,"invoice_issued":False,
        "posting_enabled":False,"execution_authorized":False}
