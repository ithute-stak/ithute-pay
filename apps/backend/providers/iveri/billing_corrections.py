"""Append-only corrections of rejected offline billing previews."""
from sqlalchemy import select
from database.models.iveri_billing import IVeriBillingPreview
from services.card_due_worker import lock_due_application
from .billing_reviews import _owned, _review
from .billing_previews import _canonical, _digest, _validate, MAX_BYTES
from .commission_reporting import commission_statement


def correct_preview(db, *, merchant_id, application_id, preview_id, expected_digest):
    lock_due_application(db,merchant_id=merchant_id,application_id=application_id)
    prior=_owned(db,merchant_id,application_id,preview_id)
    if expected_digest!=prior.evidence_sha256:
        raise ValueError("Original evidence changed")
    review=_review(db,prior)
    if review is None or review.state!="rejected" or review.decision_reason!="history_changed":
        raise ValueError("Independent rejection for changed history required")
    child=db.scalar(select(IVeriBillingPreview).where(
        IVeriBillingPreview.supersedes_id==prior.id).execution_options(populate_existing=True))
    latest=db.scalar(select(IVeriBillingPreview).where(
        IVeriBillingPreview.application_id==application_id,
        IVeriBillingPreview.starts_on==prior.starts_on)
        .order_by(IVeriBillingPreview.revision.desc()).limit(1))
    report=commission_statement(db,merchant_id=merchant_id,application_id=application_id,
        starts_on=prior.starts_on,ends_on=prior.ends_on)
    encoded=_canonical(merchant_id,application_id,report)
    if len(encoded)>MAX_BYTES or encoded==prior.snapshot_json:
        raise ValueError("Changed quotation evidence required")
    if child is not None:
        _validate(child,merchant_id,application_id)
        if (child.starts_on!=prior.starts_on or child.revision!=prior.revision+1
                or child.id!=latest.id or child.snapshot_json!=encoded):
            raise ValueError("Correction already exists or history changed again")
        return child
    if latest.id!=prior.id or prior.revision>=100:
        raise ValueError("Only the latest rejected revision may be corrected")
    row=IVeriBillingPreview(application_id=application_id,starts_on=prior.starts_on,
        ends_on=prior.ends_on,revision=prior.revision+1,supersedes_id=prior.id,
        snapshot_json=encoded,evidence_sha256=_digest(encoded),quoted_count=report["quoted_count"],
        quoted_commission_minor=sum(x["commission_minor"] for x in report["lines"]))
    db.add(row);db.flush()
    return row
