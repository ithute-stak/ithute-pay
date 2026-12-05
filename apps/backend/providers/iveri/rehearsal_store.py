"""Internal fixture persistence. No API, real transport, or ledger authority."""
import hashlib
import json
from decimal import Decimal
from datetime import datetime
import httpx
from sqlalchemy import select
from database.models import ProviderConfiguration
from database.models.iveri import IVeriAttempt, IVeriJournalPreparation, IVeriRehearsalRecord, IVeriCommandClaim
from .pricing_store import _draft
from .journal_preparation import prepare_journal
from .credential_binding import credential_revision
from .authentication import DigestCredentials
from .config import IVeriTestConfig
from .cards import CardToken
from .transaction_rehearsal import rehearse_tokenized_debit, MAX_REHEARSAL_MINOR

# Synthetic fixture only; never accept an actual customer instrument here.
FIXTURE_CREDENTIALS=DigestCredentials(IVeriTestConfig("11111111-1111-4111-8111-111111111111",
    "22222222-2222-4222-8222-222222222222"),"synthetic-rehearsal-secret")
FIXTURE_TOKEN=CardToken("33333333-3333-4333-8333-333333333333","1234........5678","1229")


def run_prepared_fixture(db, *, merchant_id, application_id, draft_id, now,
                         debit_transport, status_transport):
    if type(debit_transport) is not httpx.MockTransport or type(status_transport) is not httpx.MockTransport:
        raise ValueError("Offline transports required")
    if not isinstance(now,datetime) or now.utcoffset() is None or now.timestamp()<0:
        raise ValueError("Invalid fixture timestamp")
    scope=dict(merchant_id=merchant_id,application_id=application_id,draft_id=draft_id)
    draft=_draft(db,merchant_id,application_id,draft_id)
    if draft.state!="draft" or not 1<=draft.amount_minor<=MAX_REHEARSAL_MINOR:
        raise ValueError("Prepared draft outside fixture scope")
    prep=db.scalar(select(IVeriJournalPreparation).where(IVeriJournalPreparation.draft_id==draft.id)
        .with_for_update().execution_options(populate_existing=True))
    if prep is None:
        raise ValueError("Existing blocked journal preparation required")
    # Recompute the existing fingerprint and check current credential binding.
    validated=prepare_journal(db,**scope)
    if validated["journal_preparation_id"]!=prep.id:
        raise ValueError("Preparation mismatch")
    attempt=db.get(IVeriAttempt,prep.attempt_id,populate_existing=True)
    if db.get(IVeriCommandClaim,attempt.id) is not None:
        raise ValueError("Existing command claim requires reconciliation")
    cfg=db.scalar(select(ProviderConfiguration).where(
        ProviderConfiguration.merchant_id==merchant_id,ProviderConfiguration.application_id==application_id,
        ProviderConfiguration.provider=="iveri",ProviderConfiguration.environment=="sandbox",
        ProviderConfiguration.mode=="disabled",ProviderConfiguration.enabled.is_(False))
        .with_for_update().execution_options(populate_existing=True))
    if cfg is None or not cfg.api_key_ciphertext or credential_revision(cfg.api_key_ciphertext)!=attempt.credential_revision:
        raise ValueError("Current test configuration required")
    fingerprint=hashlib.sha256(json.dumps({"schema":1,"preparation":prep.id,"fingerprint":prep.fingerprint,
        "fixture":"synthetic-token-v2"},sort_keys=True,separators=(",",":")).encode("ascii")).hexdigest()
    existing=db.get(IVeriRehearsalRecord,attempt.id,populate_existing=True)
    if existing is not None:
        if existing.preparation_id!=prep.id or existing.fingerprint!=fingerprint or existing.source!="offline_fixture":
            raise ValueError("Stored rehearsal conflict")
        return payload(existing)
    result=rehearse_tokenized_debit(FIXTURE_CREDENTIALS,FIXTURE_TOKEN,amount=Decimal(draft.amount_minor)/100,
        reference="fixture-"+fingerprint[:40],trace="trace-"+fingerprint[40:],now=now,debit_transport=debit_transport,
        status_transport=status_transport)
    row=IVeriRehearsalRecord(attempt_id=attempt.id,preparation_id=prep.id,fingerprint=fingerprint,
        debit_outcome=result.debit_outcome,status_outcome=result.status_outcome,outcome=result.outcome)
    db.add(row);db.flush()
    return payload(row)


def payload(row):
    return {"attempt_id":row.attempt_id,"preparation_id":row.preparation_id,"fingerprint":row.fingerprint,
        "debit_outcome":row.debit_outcome,"status_outcome":row.status_outcome,"outcome":row.outcome,
        "source":"offline_fixture","retry_authorized":False,"provider_certified":False,
        "execution_authorized":False,"posting_enabled":False}
