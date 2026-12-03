"""Persistent non-dispatchable draft service. Caller owns transaction and auth."""
from decimal import Decimal
import re
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from database.models import Application, Merchant, IVeriTransactionDraft
from .cards import minor_units


def _scope(merchant_id, application_id):
    return select(Application.id).join(Merchant, Merchant.id == Application.merchant_id).where(
        Application.id == application_id, Application.merchant_id == merchant_id,
        Application.environment == "test", Application.status == "active", Merchant.status == "active")


def create_draft(db: Session, *, merchant_id: str, application_id: str,
                 key: str, reference: str, amount: Decimal) -> IVeriTransactionDraft:
    if db.scalar(_scope(merchant_id, application_id)) is None:
        raise ValueError("Unavailable test application")
    if any(not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", v) for v in (key, reference)):
        raise ValueError("Invalid draft identifier")
    units = int(minor_units(amount))
    lookup = select(IVeriTransactionDraft).where(
        IVeriTransactionDraft.application_id == application_id,
        IVeriTransactionDraft.idempotency_key == key)
    existing = db.scalar(lookup)
    if existing is None:
        try:
            with db.begin_nested():
                existing = IVeriTransactionDraft(application_id=application_id,
                    idempotency_key=key, reference=reference, amount_minor=units,
                    currency="LSL", state="draft", version=0)
                db.add(existing)
                db.flush()
        except IntegrityError:
            existing = db.scalar(lookup)
            if existing is None:
                raise ValueError("Conflicting draft reference") from None
    if existing.reference != reference or existing.amount_minor != units or existing.currency != "LSL":
        raise ValueError("Idempotency key reused with different terms")
    return existing


def transition(db: Session, *, merchant_id: str, application_id: str,
               draft_id: str, expected_version: int, target: str) -> bool:
    allowed = {"review": ("draft",), "cancelled": ("draft", "review")}
    if target not in allowed or expected_version < 0:
        raise ValueError("Unsupported draft transition")
    row = IVeriTransactionDraft
    result = db.execute(update(row).where(row.id == draft_id,
        row.application_id == application_id, row.application_id.in_(_scope(merchant_id, application_id)),
        row.version == expected_version, row.state.in_(allowed[target])
    ).values(state=target, version=row.version + 1))
    return result.rowcount == 1
