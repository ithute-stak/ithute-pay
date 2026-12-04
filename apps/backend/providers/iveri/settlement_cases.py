"""Internal fixture review only; caller must supply authenticated operator identities."""
import hashlib
import json
import re
from datetime import datetime, timezone
from uuid import UUID
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from database.models import IVeriSettlementCase
from services.collection_drafts import _scope
from .settlement_reconciliation import assess_direct_settlement


def _actor(value):
    try:
        parsed=UUID(value)
        if not parsed.int:
            raise ValueError()
        return str(parsed)
    except (TypeError,ValueError,AttributeError):
        raise ValueError("Invalid operator identity") from None


def _scope_check(db,merchant_id,application_id):
    if db.scalar(_scope(merchant_id,application_id)) is None:
        raise ValueError("Unavailable test application")


def record_case(db, *, merchant_id, application_id, acquirer, merchant_usn, cycle,
                expected, reported, deposits, submitted_by):
    _scope_check(db,merchant_id,application_id)
    actor=_actor(submitted_by)
    if not isinstance(acquirer,str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,32}",acquirer):
        raise ValueError("Invalid acquirer")
    result=assess_direct_settlement(merchant_id=merchant_id,acquirer=acquirer,
        merchant_usn=merchant_usn,cycle=cycle,expected=expected,reported=reported,deposits=deposits)
    if result["outcome"]!="review_required":
        raise ValueError("No discrepancy case required")
    def rows(values):
        return sorted((x.recon_reference,int(x.gross*100),int(x.provider_cost*100)) for x in values)
    evidence={"schema":1,"merchant":merchant_id,"application":application_id,
        "acquirer":acquirer,"merchant_usn":merchant_usn,"cycle":cycle,"currency":"LSL",
        "expected":rows(expected),"reported":rows(reported),
        "deposits":sorted((x.deposit_reference,int(x.amount*100)) for x in deposits)}
    fingerprint=hashlib.sha256(json.dumps(evidence,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    terms=dict(acquirer=acquirer,merchant_usn=merchant_usn,cycle=cycle,
        expected_minor=int(result["expected_provider_net"]*100),
        reported_minor=int(result["reported_provider_net"]*100),bank_minor=int(result["bank_total"]*100),
        discrepancies=result["transaction_discrepancies"],reasons=",".join(result["reasons"]))
    lookup=select(IVeriSettlementCase).where(IVeriSettlementCase.application_id==application_id,
        IVeriSettlementCase.evidence_sha256==fingerprint).execution_options(populate_existing=True)
    row=db.scalar(lookup)
    if row is None:
        try:
            with db.begin_nested():
                row=IVeriSettlementCase(application_id=application_id,evidence_sha256=fingerprint,
                    submitted_by=actor,**terms)
                db.add(row);db.flush()
        except IntegrityError:
            row=db.scalar(lookup)
            if row is None:
                raise ValueError("Conflicting case evidence") from None
    if any(getattr(row,k)!=v for k,v in terms.items()):
        raise ValueError("Stored evidence summary mismatch")
    return row


def _owned(db,merchant_id,application_id,case_id):
    row=db.scalar(select(IVeriSettlementCase).where(IVeriSettlementCase.id==case_id,
        IVeriSettlementCase.application_id==application_id,
        IVeriSettlementCase.application_id.in_(_scope(merchant_id,application_id))
        ).with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise ValueError("Unavailable case")
    return row


def review_case(db, *, merchant_id, application_id, case_id, reviewed_by, expected_version, accept):
    actor=_actor(reviewed_by)
    if type(expected_version) is not int or type(accept) is not bool:
        raise ValueError("Invalid review terms")
    row=_owned(db,merchant_id,application_id,case_id)
    if row.state!="open" or row.version!=expected_version or actor==row.submitted_by:
        raise ValueError("Case state, version or reviewer conflict")
    row.reviewed_by=actor
    row.reviewed_at=datetime.now(timezone.utc)
    row.state="reviewed" if accept else "rejected"
    row.version+=1
    db.flush()
    return row


def case_payload(row):
    return {"id":row.id,"acquirer":row.acquirer,"cycle":row.cycle,"currency":"LSL",
        "expected_minor":row.expected_minor,"reported_minor":row.reported_minor,"bank_minor":row.bank_minor,
        "bank_difference_minor":row.bank_minor-row.reported_minor,"discrepancies":row.discrepancies,
        "reasons":row.reasons.split(","),"state":row.state,"version":row.version,
        "source":"offline_fixture","settlement_verified":False,"posting_enabled":False,"execution_authorized":False}


def list_cases(db, *, merchant_id, application_id, limit=50):
    _scope_check(db,merchant_id,application_id)
    if type(limit) is not int or not 1<=limit<=200:
        raise ValueError("Invalid case limit")
    rows=db.scalars(select(IVeriSettlementCase).where(IVeriSettlementCase.application_id==application_id)
        .order_by(IVeriSettlementCase.created_at.desc(),IVeriSettlementCase.id).limit(limit)).all()
    return [case_payload(row) for row in rows]
