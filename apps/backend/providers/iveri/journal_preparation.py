"""Prepare a unique hypothetical journal without touching the financial ledger."""
import hashlib
import json
from .attempts import reserve_attempt
from sqlalchemy import select
from database.models.iveri import IVeriAttempt, IVeriPricingSnapshot, IVeriJournalPreparation
from .pricing_store import _draft, frozen_preview


def prepare_journal(db, *, merchant_id, application_id, draft_id):
    draft = _draft(db, merchant_id, application_id, draft_id)
    if draft.state != "draft" or draft.currency != "LSL":
        raise ValueError("Unreviewed LSL draft required")
    attempt = db.scalar(select(IVeriAttempt).where(IVeriAttempt.draft_id == draft.id).execution_options(populate_existing=True))
    snapshot = db.scalar(select(IVeriPricingSnapshot).where(IVeriPricingSnapshot.draft_id == draft.id).execution_options(populate_existing=True))
    if attempt is None or not attempt.credential_revision or snapshot is None:
        raise ValueError("Bound attempt and frozen pricing required")
    # Revalidate current credentials against the already-reserved attempt.
    attempt = reserve_attempt(db, merchant_id=merchant_id, application_id=application_id, draft_id=draft_id)
    preview = frozen_preview(db, merchant_id=merchant_id, application_id=application_id, draft_id=draft_id)
    payload = {
        "merchant":merchant_id,"application":application_id,"draft":draft.id,
        "fingerprint_schema":2,"draft_reference":draft.reference,"draft_key":draft.idempotency_key,
        "draft_version":draft.version,"draft_currency":draft.currency,
        "attempt":attempt.id,"credential_revision":attempt.credential_revision,
        "provider_application":attempt.provider_application_id,"trace":attempt.trace,
        "snapshot":snapshot.id,"amount_minor":snapshot.amount_minor,
        "provider_cost_minor":snapshot.provider_cost_minor,"commission_minor":snapshot.commission_minor,
        "rate":snapshot.rate,"agreement_id":snapshot.agreement_id,"agreement_version":snapshot.agreement_version,
        "reference":preview.reference,"currency":preview.currency,"mode":preview.mode,
        "lines":[[x.account,int(x.debit*100),int(x.credit*100)] for x in preview.lines],
    }
    fingerprint = hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    row = db.scalar(select(IVeriJournalPreparation).where(IVeriJournalPreparation.draft_id == draft.id).execution_options(populate_existing=True))
    if row is not None:
        if (row.fingerprint != fingerprint or row.attempt_id != attempt.id or row.snapshot_id != snapshot.id
                or row.commission_minor != snapshot.commission_minor or row.state != "blocked"):
            raise ValueError("Journal preparation conflict")
    else:
        row = IVeriJournalPreparation(draft_id=draft.id,snapshot_id=snapshot.id,attempt_id=attempt.id,
            fingerprint=fingerprint,commission_minor=snapshot.commission_minor,state="blocked")
        db.add(row); db.flush()
    return {"journal_preparation_id":row.id,"journal_state":"blocked","posting_enabled":False}
