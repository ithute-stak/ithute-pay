"""Reconcile existing notification and status evidence without authenticating callbacks.

No public ingress, no provider signing scheme assumption, no financial posting.
The caller must authorize access to the merchant's test application.
"""
from sqlalchemy import select
from database.models.iveri import (
    IVeriAttempt, IVeriNotificationReceipt, IVeriVerificationObservation,
)
from .pricing_store import _draft


def review_callback_evidence(db, *, merchant_id, application_id, draft_id):
    draft = _draft(db, merchant_id, application_id, draft_id)
    attempt = db.scalar(select(IVeriAttempt).where(IVeriAttempt.draft_id == draft.id))
    if attempt is None:
        raise ValueError("Reserved attempt required")
    receipts = db.scalars(select(IVeriNotificationReceipt).where(
        IVeriNotificationReceipt.draft_id == draft.id).limit(2)).all()
    # Do not return provider identities, references, fingerprints or raw bodies.
    status_rows = db.execute(select(
        IVeriVerificationObservation.request_id,
        IVeriVerificationObservation.outcome,
        IVeriVerificationObservation.code,
        IVeriVerificationObservation.source,
    ).where(IVeriVerificationObservation.attempt_id == attempt.id).distinct().limit(100)).all()
    if (draft.state == "review" or len(receipts) > 1
            or any(r.conflict_count for r in receipts)):
        outcome = "quarantined"
    elif not receipts:
        outcome = "awaiting_notification"
    elif receipts[0].outcome != "unverified_success":
        outcome = "review_required"
    elif not status_rows:
        outcome = "awaiting_status_verification"
    else:
        # A later approval cannot erase prior inconsistent status evidence.
        expected = receipts[0].provider_identity
        consistent = all(
            request_id is not None
            and attempt.provider_application_id + ":" + request_id == expected
            and observed == "unverified_reported_approval"
            and code == "0"
            and source == "offline_fixture"
            for request_id, observed, code, source in status_rows
        )
        outcome = "consistent_unverified_evidence" if consistent and len(status_rows) < 100 else "quarantined"
    return {
        "schema_version": 1,
        "outcome": outcome,
        "source": "offline_fixture",
        "notification_present": bool(receipts),
        "status_evidence_present": bool(status_rows),
        "sender_authenticated": False,
        "provider_certified": False,
        "payment_verified": False,
        "posting_enabled": False,
        "execution_authorized": False,
        "retry_authorized": False,
    }
