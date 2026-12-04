"""Internal quotation only; provider costs are synthetic inputs, not confirmed tariffs."""
from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import select
from database.models import Merchant, CardRefundDraft
from database.models.card_refund import CardRefundFeeSnapshot
from database.models.iveri import IVeriAgreement
from providers.iveri.pricing import IVeriPricingPolicy, quote
from .card_refunds import _original


def freeze_refund_fee(db, *, merchant_id, application_id, original_id, refund_id, provider_cost_minor):
    if type(provider_cost_minor) is not int or not 0<=provider_cost_minor<=9999999999:
        raise ValueError("Invalid provider cost fixture")
    merchant=db.scalar(select(Merchant).where(Merchant.id==merchant_id,Merchant.status=="active").with_for_update())
    if merchant is None:
        raise ValueError("Unavailable merchant")
    original=_original(db,merchant_id,application_id,original_id)
    refund=db.scalar(select(CardRefundDraft).where(CardRefundDraft.id==refund_id,
        CardRefundDraft.original_id==original.id).with_for_update().execution_options(populate_existing=True))
    if refund is None:
        raise ValueError("Unavailable refund")
    existing=db.get(CardRefundFeeSnapshot,refund.id)
    if existing is not None:
        if existing.principal_minor!=refund.amount_minor or existing.provider_cost_minor!=provider_cost_minor:
            raise ValueError("Conflicting frozen refund quote")
        return existing
    if refund.state!="blocked":
        raise ValueError("Refund no longer reserved")
    agreements=db.scalars(select(IVeriAgreement).where(IVeriAgreement.merchant_id==merchant_id,
        IVeriAgreement.status=="approved").execution_options(populate_existing=True)).all()
    if len(agreements)>1:
        raise ValueError("Ambiguous commercial agreement")
    agreement=agreements[0] if agreements else None
    policy=IVeriPricingPolicy()
    if agreement is not None:
        stamp=agreement.approved_at
        if stamp is None or not agreement.approved_by or agreement.approved_by==agreement.proposed_by:
            raise ValueError("Invalid approval evidence")
        if stamp.tzinfo is None:
            stamp=stamp.replace(tzinfo=timezone.utc)
        if stamp>datetime.now(timezone.utc):
            raise ValueError("Future approval")
        policy=IVeriPricingPolicy(refund_fee_lsl=agreement.refund_fee)
    fees=quote("refund",Decimal(refund.amount_minor)/100,Decimal(provider_cost_minor)/100,policy=policy)
    row=CardRefundFeeSnapshot(refund_id=refund.id,principal_minor=refund.amount_minor,
        provider_cost_minor=provider_cost_minor,commission_minor=int(fees.commission*100),
        agreement_id=agreement.id if agreement else None,agreement_version=agreement.version if agreement else None)
    db.add(row);db.flush()
    return row


def fee_payload(row):
    return {"refund_id":row.refund_id,"principal_minor":row.principal_minor,
        "provider_cost_minor":row.provider_cost_minor,"commission_minor":row.commission_minor,
        "total_merchant_cost_minor":row.principal_minor+row.provider_cost_minor+row.commission_minor,
        "currency":"LSL","source":"offline_fixture","posting_enabled":False,"execution_authorized":False}
