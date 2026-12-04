"""Internal synthetic refund lifecycle. No provider calls or ledger posting."""
import re
from sqlalchemy import select, update, func
from sqlalchemy.exc import IntegrityError
from database.models import CardRefundOriginal, CardRefundDraft
from .collection_drafts import _scope


def _identity(value):
    if not isinstance(value,str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}",value):
        raise ValueError("Invalid refund identity")


def _amount(value):
    if type(value) is not int or not 1<=value<=9999999999:
        raise ValueError("Invalid refund amount")


def register_original_fixture(db, *, merchant_id, application_id, reference, amount_minor):
    _identity(reference);_amount(amount_minor)
    if db.scalar(_scope(merchant_id,application_id)) is None:
        raise ValueError("Unavailable test application")
    lookup=select(CardRefundOriginal).where(CardRefundOriginal.application_id==application_id,
        CardRefundOriginal.reference==reference)
    row=db.scalar(lookup)
    if row is None:
        try:
            with db.begin_nested():
                row=CardRefundOriginal(application_id=application_id,reference=reference,amount_minor=amount_minor)
                db.add(row);db.flush()
        except IntegrityError:
            row=db.scalar(lookup)
            if row is None:
                raise ValueError("Original fixture conflict") from None
    if row.amount_minor!=amount_minor or row.source!="offline_fixture":
        raise ValueError("Original terms conflict")
    return row


def _original(db,merchant_id,application_id,original_id):
    row=db.scalar(select(CardRefundOriginal).where(CardRefundOriginal.id==original_id,
        CardRefundOriginal.application_id==application_id,
        CardRefundOriginal.application_id.in_(_scope(merchant_id,application_id)),
        CardRefundOriginal.source=="offline_fixture"
    ).with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise ValueError("Unavailable original fixture")
    total=db.scalar(select(func.coalesce(func.sum(CardRefundDraft.amount_minor),0)).where(
        CardRefundDraft.original_id==row.id,CardRefundDraft.state=="blocked"))
    if total!=row.reserved_minor:
        raise ValueError("Refund balance requires review")
    return row


def reserve_refund(db, *, merchant_id, application_id, original_id, key, amount_minor):
    _identity(key);_amount(amount_minor)
    original=_original(db,merchant_id,application_id,original_id)
    lookup=select(CardRefundDraft).where(CardRefundDraft.original_id==original_id,
        CardRefundDraft.idempotency_key==key)
    row=db.scalar(lookup)
    if row is not None:
        if row.amount_minor!=amount_minor:
            raise ValueError("Refund key reused with different amount")
        return row
    try:
        with db.begin_nested():
            result=db.execute(update(CardRefundOriginal).where(CardRefundOriginal.id==original_id,
                CardRefundOriginal.reserved_minor<=CardRefundOriginal.amount_minor-amount_minor
            ).values(reserved_minor=CardRefundOriginal.reserved_minor+amount_minor))
            if result.rowcount!=1:
                raise ValueError("Refund exceeds available principal")
            row=CardRefundDraft(original_id=original_id,idempotency_key=key,amount_minor=amount_minor)
            db.add(row);db.flush()
    except IntegrityError:
        row=db.scalar(lookup)
        if row is None or row.amount_minor!=amount_minor:
            raise ValueError("Refund reservation conflict") from None
    return row


def cancel_refund(db, *, merchant_id, application_id, original_id, refund_id, expected_version):
    if type(expected_version) is not int or expected_version<0:
        raise ValueError("Invalid refund version")
    original=_original(db,merchant_id,application_id,original_id)
    row=db.scalar(select(CardRefundDraft).where(CardRefundDraft.id==refund_id,
        CardRefundDraft.original_id==original.id).with_for_update().execution_options(populate_existing=True))
    if row is None or row.state!="blocked" or row.version!=expected_version:
        raise ValueError("Refund state or version conflict")
    with db.begin_nested():
        result=db.execute(update(CardRefundOriginal).where(CardRefundOriginal.id==original.id,
            CardRefundOriginal.reserved_minor>=row.amount_minor
        ).values(reserved_minor=CardRefundOriginal.reserved_minor-row.amount_minor))
        if result.rowcount!=1:
            raise ValueError("Refund balance requires review")
        row.state="cancelled";row.version+=1
        db.flush()
    return row


def refund_payload(row):
    return {"id":row.id,"original_id":row.original_id,"amount_minor":row.amount_minor,
        "currency":"LSL","state":row.state,"version":row.version,
        "dispatch_enabled":False,"posting_enabled":False,"execution_authorized":False}
