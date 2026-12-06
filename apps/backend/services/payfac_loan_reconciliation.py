"""Authenticated lender assertion -> offline PayFac loan reservation and reconciliation.

No payment instruction, settlement confirmation, retry or balance mutation.
The caller owns the transaction. Existing local consent and token checks apply.
"""
from datetime import date
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from database.models import CardConsent, CardInstallment, CollectionDraft, PaymentToken
from database.models.collection import CollectionTokenBinding, LenderRepaymentSnapshot, LoanRepaymentHold
from database.models.iveri_payfac import IVeriPayfacInstallmentRoute, IVeriPayfacLoanBinding
from database.schemas.collections import LoanRepaymentPreview
from .card_due_worker import lock_due_application
from .collection_drafts import _scope
from .lender_repayment_snapshots import _latest
from .loan_repayment_holds import reserve_loan_fixture, lifecycle_payload
from .payfac_installment_routes import route_payload


def _hold(db, merchant_id, application_id, loan_reference):
    return db.scalar(select(LoanRepaymentHold).where(
        LoanRepaymentHold.application_id==application_id,
        LoanRepaymentHold.application_id.in_(_scope(merchant_id,application_id)),
        LoanRepaymentHold.loan_reference==loan_reference)
        .with_for_update().execution_options(populate_existing=True))


def _evidence(db, hold):
    link=db.get(IVeriPayfacLoanBinding,hold.id)
    if link is None:
        raise ValueError("Loan hold has no authenticated PayFac binding")
    snapshot=db.get(LenderRepaymentSnapshot,link.snapshot_id)
    route=db.get(IVeriPayfacInstallmentRoute,link.route_installment_id)
    if (snapshot is None or route is None or snapshot.application_id!=hold.application_id
            or route.application_id!=hold.application_id or route.installment_id!=hold.installment_id
            or route.draft_id!=hold.draft_id or snapshot.loan_reference!=hold.loan_reference
            or snapshot.installment_reference!=hold.installment_reference
            or snapshot.installment_reference!=hold.installment_id
            or snapshot.version!=hold.snapshot_version
            or snapshot.installment_remaining_minor!=hold.amount_minor):
        raise ValueError("Inconsistent PayFac loan evidence")
    return link,snapshot,route


def _payload(db, hold):
    _,snapshot,route=_evidence(db,hold)
    history=lifecycle_payload(db,hold)
    draft=db.get(CollectionDraft,hold.draft_id,populate_existing=True)
    item=db.get(CardInstallment,hold.installment_id,populate_existing=True)
    cancelled=history["lifecycle_state"]=="cancelled_offline"
    if (draft is None or item is None or draft.application_id!=hold.application_id
            or draft.provider!="iveri" or draft.payment_method!="card" or draft.currency!="LSL"
            or item.draft_id!=draft.id or draft.amount_minor!=hold.amount_minor
            or item.amount_minor!=hold.amount_minor
            or (draft.state,item.state)!=(("cancelled","cancelled") if cancelled else ("draft","reserved"))):
        raise ValueError("Inconsistent local reservation")
    latest=_latest(db,hold.application_id,hold.loan_reference)
    return {**history,"source":"authenticated_test_application_assertion",
        "loan_reference":hold.loan_reference,"installment_reference":hold.installment_reference,
        "snapshot_id":snapshot.id,"snapshot_fingerprint":snapshot.fingerprint,
        "snapshot_is_latest":latest is not None and latest.id==snapshot.id,
        "payfac_route":route_payload(route),"historical_snapshot":True,
        "reconciliation_status":history["lifecycle_state"] if history["lifecycle_state"]!="held"
                                  else "awaiting_provider_evidence",
        "debt_verified":False,"settlement_verified":False,"provider_certified":False,
        "live_enabled":False}


def read_bound_loan(db, *, merchant_id, application_id, loan_reference):
    hold=_hold(db,merchant_id,application_id,loan_reference)
    if hold is None or db.get(IVeriPayfacLoanBinding,hold.id) is None:
        return None
    return _payload(db,hold)


def reserve_bound_loan(db, *, merchant_id, application_id, loan_reference, draft_id,
                       expected_snapshot_version, expected_snapshot_fingerprint,
                       expected_installment_version, today, confirm_synthetic_only):
    if (type(today) is not date or confirm_synthetic_only is not True
            or type(expected_snapshot_version) is not int or expected_snapshot_version<1
            or type(expected_installment_version) is not int
            or not 0<=expected_installment_version<=2147483646):
        raise ValueError("Explicit synthetic revision required")
    lock_due_application(db,merchant_id=merchant_id,application_id=application_id)
    hold=_hold(db,merchant_id,application_id,loan_reference)
    if hold is not None:
        link,snapshot,_=_evidence(db,hold)
        if (hold.draft_id!=draft_id or snapshot.version!=expected_snapshot_version
                or snapshot.fingerprint!=expected_snapshot_fingerprint
                or link.reserved_from_version!=expected_installment_version):
            raise ValueError("Existing loan reservation requires reconciliation")
        return _payload(db,hold)
    snapshot=_latest(db,application_id,loan_reference)
    if (snapshot is None or snapshot.version!=expected_snapshot_version
            or snapshot.fingerprint!=expected_snapshot_fingerprint
            or snapshot.as_of!=today or snapshot.due_on!=today or snapshot.currency!="LSL"):
        raise ValueError("Current matching lender assertion required")
    # The lender assertion identifies the actual scoped installment; the
    # token/customer and consent must also match the existing card draft.
    match=db.execute(select(CollectionDraft,CardInstallment,CardConsent).select_from(CollectionDraft)
        .join(CollectionTokenBinding,CollectionTokenBinding.draft_id==CollectionDraft.id)
        .join(PaymentToken,PaymentToken.id==CollectionTokenBinding.token_id)
        .join(CardConsent,CardConsent.token_id==PaymentToken.id)
        .join(CardInstallment,CardInstallment.consent_id==CardConsent.id)
        .where(CollectionDraft.id==draft_id,CollectionDraft.application_id==application_id,
            CollectionDraft.state=="draft",CollectionDraft.provider=="iveri",
            CollectionDraft.payment_method=="card",CollectionDraft.currency=="LSL",
            PaymentToken.application_id==application_id,PaymentToken.customer_id==snapshot.customer_id,
            CardInstallment.id==snapshot.installment_reference)).one_or_none()
    if match is None:
        raise ValueError("Unavailable scoped installment and draft")
    draft,item,consent=match
    # Generic local consent does not record partial-payment permission.
    # Accept the exact asserted due amount, never infer consent to a lower one.
    if (item.amount_minor!=draft.amount_minor or draft.amount_minor!=snapshot.installment_remaining_minor
            or not 0<draft.amount_minor<=min(snapshot.outstanding_minor,consent.maximum_minor)):
        raise ValueError("Exact locally authorized installment amount required")
    fixture=LoanRepaymentPreview(loan_reference=loan_reference,installment_reference=item.id,
        snapshot_version=snapshot.version,outstanding_minor=snapshot.outstanding_minor,
        installment_remaining_minor=snapshot.installment_remaining_minor,requested_minor=draft.amount_minor,
        mandate_remaining_minor=consent.maximum_minor,mandate_maximum_minor=consent.maximum_minor,
        partial_amount_allowed=False,prior_attempt="none",mandate_state="active",
        due_on=today.isoformat(),confirm_synthetic_only=True)
    try:
        with db.begin_nested():
            result=reserve_loan_fixture(db,merchant_id=merchant_id,application_id=application_id,
                installment_id=item.id,draft_id=draft_id,snapshot=fixture,today=today,
                expected_version=expected_installment_version)
            route=db.get(IVeriPayfacInstallmentRoute,item.id)
            if route is None or route.application_id!=application_id or route.draft_id!=draft_id:
                raise ValueError("Reviewed PayFac route required")
            hold=db.get(LoanRepaymentHold,result["id"])
            db.add(IVeriPayfacLoanBinding(hold_id=hold.id,snapshot_id=snapshot.id,
                route_installment_id=route.installment_id,reserved_from_version=expected_installment_version))
            db.flush()
            return _payload(db,hold)
    except IntegrityError:
        raise ValueError("Conflicting PayFac loan binding") from None
