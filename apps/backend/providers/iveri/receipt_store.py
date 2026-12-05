"""Internal rehearsal only. No public ingress, provider authentication or posting."""
from decimal import Decimal
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from database.models.iveri import IVeriNotificationReceipt, IVeriTransactionDraft
from .draft_service import _scope
from .notifications import ExpectedNotification, inspect_notification


def record_fixture(db: Session, *, merchant_id: str, application_id: str,
                   draft_id: str, provider_application_id: str, trace: str,
                   body: bytes) -> str:
    # Provider application and trace are trusted fixture inputs, not callback data.
    draft = db.scalar(select(IVeriTransactionDraft).where(
        IVeriTransactionDraft.id == draft_id,
        IVeriTransactionDraft.application_id == application_id,
        IVeriTransactionDraft.application_id.in_(_scope(merchant_id, application_id)))
        .with_for_update().execution_options(populate_existing=True))
    if draft is None or draft.state == "cancelled":
        raise ValueError("Unavailable test draft")
    evidence = inspect_notification(body, ExpectedNotification(provider_application_id,
        draft.reference, trace, Decimal(draft.amount_minor) / 100, draft.currency))
    if evidence.outcome not in {"unverified_success","unverified_review"} or not evidence.identity or not evidence.fingerprint:
        return evidence.outcome
    model = IVeriNotificationReceipt
    lookup = select(model).where(model.provider_identity == evidence.identity)
    row = db.scalar(lookup)
    if row is None:
        # Same draft is locked across receipt writers on PostgreSQL. A second
        # provider request identity is evidence of ambiguity, not another payment.
        previous = db.scalar(select(model.id).where(model.draft_id == draft.id).limit(1))
        try:
            with db.begin_nested():
                db.add(model(draft_id=draft.id, provider_identity=evidence.identity,
                    fingerprint=evidence.fingerprint, outcome=evidence.outcome, conflict_count=0))
                db.flush()
            if previous is not None:
                db.execute(update(model).where(model.draft_id == draft.id)
                    .values(conflict_count=model.conflict_count + 1))
                return "multiple_provider_identities"
            return "recorded_unverified"
        except IntegrityError:
            row = db.scalar(lookup)
            if row is None:
                raise
    if row.draft_id != draft.id:
        # Quarantine the existing identity and the incoming draft. Never transfer
        # receipt ownership or expose the other application's identifiers.
        db.execute(update(model).where(model.id == row.id)
            .values(conflict_count=model.conflict_count + 1))
        db.execute(update(IVeriTransactionDraft).where(
            IVeriTransactionDraft.id == draft.id, IVeriTransactionDraft.state == "draft")
            .values(state="review", version=IVeriTransactionDraft.version + 1))
        return "identity_scope_conflict"
    if row.fingerprint == evidence.fingerprint:
        return "duplicate"
    db.execute(update(model).where(model.id == row.id).values(conflict_count=model.conflict_count + 1))
    return "conflict"


def record_reserved_fixture(db: Session, *, merchant_id: str, application_id: str,
                            draft_id: str, body: bytes) -> str:
    from database.models.iveri import IVeriAttempt
    attempt = db.scalar(select(IVeriAttempt).join(
        IVeriTransactionDraft, IVeriTransactionDraft.id == IVeriAttempt.draft_id
    ).where(IVeriAttempt.draft_id == draft_id,
            IVeriTransactionDraft.application_id == application_id,
            IVeriTransactionDraft.application_id.in_(_scope(merchant_id, application_id))))
    if attempt is None:
        raise ValueError("Reserved attempt required")
    return record_fixture(db, merchant_id=merchant_id, application_id=application_id,
        draft_id=draft_id, provider_application_id=attempt.provider_application_id,
        trace=attempt.trace, body=body)
