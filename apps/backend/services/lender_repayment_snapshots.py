"""Append-only application-attested snapshots. No payment or balance authority.

Caller owns the transaction. A test API key identifies the submitting
application, not the truth of its lender assertion. Never use these rows
as a financial ledger, verified consent, or permission to debit a card.
"""
import hashlib
import json
from datetime import date
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from database.models import Application, ApiKey, PaymentCustomer
from database.models.collection import LenderRepaymentSnapshot
from database.schemas.collections import LenderSnapshotInput
from .collection_drafts import _scope


def _latest(db, application_id, loan_reference):
    return db.scalar(select(LenderRepaymentSnapshot).where(
        LenderRepaymentSnapshot.application_id==application_id,
        LenderRepaymentSnapshot.loan_reference==loan_reference
    ).order_by(LenderRepaymentSnapshot.version.desc()).limit(1))


def _payload(row, today):
    return {"id":row.id,"customer_id":row.customer_id,"loan_reference":row.loan_reference,
        "installment_reference":row.installment_reference,"version":row.version,
        "as_of":row.as_of.isoformat(),"due_on":row.due_on.isoformat(),
        "outstanding_minor":row.outstanding_minor,"installment_remaining_minor":row.installment_remaining_minor,
        "currency":"LSL","fingerprint":row.fingerprint,
        "source":"authenticated_test_application_assertion","current_business_date":row.as_of==today,
        "debt_verified":False,"consent_verified":False,"balance_verified":False,
        "execution_authorized":False,"dispatch_enabled":False,"posting_enabled":False}


def submit_snapshot(db, *, merchant_id,application_id,key_id,data,today):
    if type(data) is not LenderSnapshotInput or type(today) is not date:
        raise ValueError("Validated snapshot required")
    data=LenderSnapshotInput.model_validate(data.model_dump())
    if date.fromisoformat(data.as_of)!=today:
        raise ValueError("Current business date required")
    # Serialize revision changes per active test application. The unique
    # constraint also rejects races on databases without FOR UPDATE.
    if db.scalar(select(Application.id).where(Application.id.in_(_scope(merchant_id,application_id)))
            .with_for_update(of=Application)) is None:
        raise ValueError("Unavailable test application")
    key=db.scalar(select(ApiKey).where(ApiKey.id==key_id,ApiKey.application_id==application_id,
        ApiKey.revoked_at.is_(None)))
    if key is None or set(key.scopes or [])!={"payments:collections:test"} or not key.prefix.startswith("ipb_test_"):
        raise ValueError("Unavailable collection key")
    customer=db.scalar(select(PaymentCustomer.id).where(PaymentCustomer.id==str(data.customer_id),
        PaymentCustomer.application_id==application_id,PaymentCustomer.state=="active"))
    if customer is None:
        raise ValueError("Unavailable test customer")
    loan=str(data.loan_reference)
    canonical=json.dumps({"schema":1,"merchant_id":merchant_id,"application_id":application_id,
        "snapshot":data.model_dump(mode="json")},sort_keys=True,separators=(",",":"))
    fingerprint=hashlib.sha256(canonical.encode()).hexdigest()
    previous=_latest(db,application_id,loan)
    if previous is not None:
        if previous.customer_id!=customer:
            raise ValueError("Loan customer cannot be reassigned")
        if previous.version==data.version and previous.fingerprint==fingerprint:
            return _payload(previous,today)
        if data.version!=previous.version+1 or date.fromisoformat(data.as_of)<previous.as_of:
            raise ValueError("Stale or conflicting lender revision")
    elif data.version!=1:
        raise ValueError("First revision must be one")
    try:
        with db.begin_nested():
            row=LenderRepaymentSnapshot(application_id=application_id,customer_id=customer,
                submitted_by_key_id=key_id,loan_reference=loan,installment_reference=str(data.installment_reference),
                version=data.version,as_of=today,due_on=date.fromisoformat(data.due_on),
                outstanding_minor=data.outstanding_minor,installment_remaining_minor=data.installment_remaining_minor,
                currency="LSL",fingerprint=fingerprint)
            db.add(row)
            db.flush()
            return _payload(row,today)
    except IntegrityError:
        raise ValueError("Concurrent or conflicting lender revision") from None


def latest_snapshot(db, *, merchant_id,application_id,loan_reference,today):
    if db.scalar(_scope(merchant_id,application_id)) is None:
        return None
    row=_latest(db,application_id,loan_reference)
    if row is None:
        return None
    return _payload(row,today)
