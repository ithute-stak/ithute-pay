"""One-shot mock Debit with a committed pre-execution claim.

Requires a dedicated session factory. No external transport, worker registration
or real payment credentials. An interrupted claim stays blocked indefinitely.
"""
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import httpx
from sqlalchemy import select, update
from database.models.iveri import IVeriAttempt, IVeriCommandClaim, IVeriTransactionDraft, IVeriRehearsalRecord
from .draft_service import _scope
from .attempts import reserve_attempt
from .rehearsal_store import FIXTURE_CREDENTIALS, FIXTURE_TOKEN
from .wire_execution import prepare_command, execute_fixture


def _payload(row):
    return {"attempt_id":row.attempt_id,"claim_id":row.claim_id,"state":row.state,
        "outcome":row.outcome or "reconciliation_required","result_code":row.result_code,
        "source":"offline_fixture","retry_authorized":False,"payment_verified":False,
        "provider_certified":False,"execution_authorized":False,"posting_enabled":False}


def _read(db,merchant_id,application_id,draft_id):
    return db.scalar(select(IVeriCommandClaim).join(IVeriAttempt,
        IVeriAttempt.id==IVeriCommandClaim.attempt_id).join(IVeriTransactionDraft,
        IVeriTransactionDraft.id==IVeriAttempt.draft_id).where(
        IVeriTransactionDraft.id==draft_id,IVeriTransactionDraft.application_id==application_id,
        IVeriTransactionDraft.application_id.in_(_scope(merchant_id,application_id))))


def inspect_claim(db, *, merchant_id, application_id, draft_id):
    row=_read(db,merchant_id,application_id,draft_id)
    if row is None:
        raise ValueError("Unavailable command claim")
    return _payload(row)


def run_claimed_fixture(session_factory, *, merchant_id, application_id, draft_id, now, transport):
    if type(transport) is not httpx.MockTransport:
        raise ValueError("Only mock financial transport permitted")
    if not isinstance(now,datetime) or now.utcoffset() is None or now.timestamp()<0:
        raise ValueError("Invalid fixture time")
    # Separate committed transaction: an exception after this point cannot
    # erase the claim or cause an automatic second invocation.
    with session_factory() as db:
        with db.begin():
            existing=_read(db,merchant_id,application_id,draft_id)
            if existing is not None:
                return _payload(existing)
            attempt=reserve_attempt(db,merchant_id=merchant_id,application_id=application_id,draft_id=draft_id)
            existing=db.get(IVeriCommandClaim,attempt.id,populate_existing=True)
            if existing is not None:
                return _payload(existing)
            if db.get(IVeriRehearsalRecord,attempt.id) is not None:
                raise ValueError("Existing rehearsal must not be repeated through this boundary")
            draft=db.get(IVeriTransactionDraft,draft_id,populate_existing=True)
            if draft is None or draft.state!="draft" or not 1<=draft.amount_minor<=100000:
                raise ValueError("Invalid fixture amount or draft")
            # Do not expose real identifiers or credentials on the fixture wire.
            claim_id=str(uuid4())
            terms=dict(token=FIXTURE_TOKEN,amount=Decimal(draft.amount_minor)/100,
                reference="fixture-"+claim_id,trace="trace-"+claim_id)
            packet=prepare_command(FIXTURE_CREDENTIALS,"Debit",now=now,**terms)
            attempt_id=attempt.id
            db.add(IVeriCommandClaim(attempt_id=attempt_id,claim_id=claim_id,packet_sha256=packet.body_sha256))
            db.flush()
    evidence=execute_fixture(FIXTURE_CREDENTIALS,packet,now=now,transport=transport,**terms)
    with session_factory() as db:
        with db.begin():
            # Bind the terminal observation to the exact claim and immutable body.
            result=db.execute(update(IVeriCommandClaim).where(
                IVeriCommandClaim.attempt_id==attempt_id,IVeriCommandClaim.claim_id==claim_id,
                IVeriCommandClaim.packet_sha256==packet.body_sha256,
                IVeriCommandClaim.state=="claimed").values(state="observed",
                    outcome=evidence.outcome,result_code=evidence.result_code))
            if result.rowcount!=1:
                raise ValueError("Command claim changed; reconciliation required")
            return _payload(db.get(IVeriCommandClaim,attempt_id,populate_existing=True))
