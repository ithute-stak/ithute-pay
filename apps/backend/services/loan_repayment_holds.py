"""Bind a synthetic lender snapshot to one durable offline collection reservation.

Caller owns the transaction. No execution, hold release or retry path exists.
Existing generic card fixture schedules are not authoritative loan schedules.
"""
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from database.models import Application, CardInstallment, CollectionDraft
from database.models.collection import LoanRepaymentHold
from .collection_drafts import _scope
from .collection_contract import preview_loan_repayment
from .card_installments import reserve_installment


def reserve_loan_fixture(db, *, merchant_id, application_id, installment_id, draft_id,
                         snapshot, today, expected_version):
    if type(expected_version) is not int or expected_version<0:
        raise ValueError("Invalid installment version")
    preview=preview_loan_repayment(snapshot,merchant_id=merchant_id,application_id=application_id,today=today)
    if preview["outcome"]!="offline_plan_prepared":
        raise ValueError("Repayment not eligible for fixture reservation")
    if db.scalar(select(Application.id).where(Application.id.in_(_scope(merchant_id,application_id)))) is None:
        raise ValueError("Unavailable test application")
    try:
        with db.begin_nested():
            # Existing reservation service validates ownership, token, consent,
            # exact amount, date and version using its established lock order.
            draft=db.scalar(select(CollectionDraft).where(CollectionDraft.id==draft_id,
                CollectionDraft.application_id==application_id))
            if draft is None or draft.amount_minor!=preview["planned_minor"]:
                raise ValueError("Draft amount does not match capped preview")
            existing=db.scalar(select(LoanRepaymentHold).where(
                LoanRepaymentHold.application_id==application_id,
                LoanRepaymentHold.loan_reference==snapshot.loan_reference))
            if existing is not None:
                raise ValueError("Unresolved loan reservation requires reconciliation")
            reserved=reserve_installment(db,merchant_id=merchant_id,application_id=application_id,
                installment_id=installment_id,draft_id=draft_id,today=today,expected_version=expected_version)
            row=LoanRepaymentHold(application_id=application_id,installment_id=reserved.id,
                draft_id=draft_id,loan_reference=snapshot.loan_reference,installment_reference=snapshot.installment_reference,
                snapshot_version=snapshot.snapshot_version,snapshot_fingerprint=preview["snapshot_fingerprint"],
                amount_minor=preview["planned_minor"],state="held")
            db.add(row);db.flush()
            return hold_payload(row)
    except IntegrityError:
        raise ValueError("Conflicting unresolved repayment reservation") from None


def hold_payload(row):
    return {"id":row.id,"installment_id":row.installment_id,"draft_id":row.draft_id,
        "snapshot_version":row.snapshot_version,"amount_minor":row.amount_minor,
        "currency":"LSL","state":"held","source":"offline_fixture","balance_verified":False,
        "mandate_verified":False,"dispatch_enabled":False,"posting_enabled":False,
        "execution_authorized":False,"retry_authorized":False}


def list_loan_holds(db, *, merchant_id, application_id):
    if db.scalar(select(Application.id).where(Application.id.in_(_scope(merchant_id,application_id)))) is None:
        raise ValueError("Unavailable test application")
    rows=db.scalars(select(LoanRepaymentHold).where(LoanRepaymentHold.application_id==application_id)
        .order_by(LoanRepaymentHold.created_at.desc(),LoanRepaymentHold.id).limit(100)).all()
    return [hold_payload(row) for row in rows]
