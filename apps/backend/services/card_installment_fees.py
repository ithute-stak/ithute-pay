"""Internal rehearsal pricing. A batch reservation is priced once, not twice."""
from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import select
from database.models import Merchant, CardInstallment, CardConsent, PaymentToken, CollectionDraft, CardBatch, CardBatchItem
from database.models.card_installment import CardInstallmentFeeSnapshot
from database.models.iveri import IVeriAgreement
from providers.iveri.pricing import IVeriPricingPolicy, quote
from .card_due_worker import lock_due_application
from .card_consents import inspect_consent_fixture


def freeze_installment_fee(db, *, merchant_id, application_id, installment_id, provider_cost_minor):
    if type(provider_cost_minor) is not int or not 0<=provider_cost_minor<=9999999999:
        raise ValueError("Invalid provider cost fixture")
    lock_due_application(db,merchant_id=merchant_id,application_id=application_id)
    merchant=db.scalar(select(Merchant).where(Merchant.id==merchant_id,
        Merchant.status=="active").with_for_update().execution_options(populate_existing=True))
    if merchant is None:
        raise ValueError("Unavailable merchant")
    row=db.scalar(select(CardInstallment).join(CardConsent,CardConsent.id==CardInstallment.consent_id)
        .join(PaymentToken,PaymentToken.id==CardConsent.token_id).where(
        CardInstallment.id==installment_id,PaymentToken.application_id==application_id)
        .execution_options(populate_existing=True))
    if row is None or not row.draft_id:
        raise ValueError("Reserved installment required")
    initial=(row.draft_id,row.consent_id,row.due_on)
    existing=db.get(CardInstallmentFeeSnapshot,row.id,populate_existing=True)
    if existing is None:
        inspection=inspect_consent_fixture(db,merchant_id=merchant_id,application_id=application_id,
            draft_id=initial[0],consent_id=initial[1],due_on=initial[2])
    row=db.scalar(select(CardInstallment).where(CardInstallment.id==installment_id)
        .with_for_update().execution_options(populate_existing=True))
    if row is None or (row.draft_id,row.consent_id,row.due_on)!=initial:
        raise ValueError("Installment changed")
    draft=db.get(CollectionDraft,row.draft_id,populate_existing=True)
    if (draft is None or draft.application_id!=application_id or draft.provider!="iveri"
            or draft.payment_method!="card" or draft.currency!="LSL" or draft.amount_minor!=row.amount_minor):
        raise ValueError("Inconsistent installment draft")
    item=db.execute(select(CardBatchItem,CardBatch).join(CardBatch,CardBatch.id==CardBatchItem.batch_id)
        .where(CardBatchItem.draft_id==draft.id)).one_or_none()
    batch_item_id=None
    operation="recurring"
    if item is not None:
        bi,batch=item
        if (bi.installment_id!=row.id or bi.outcome!="reserved" or bi.amount_minor!=row.amount_minor
                or batch.application_id!=application_id or batch.due_on!=row.due_on):
            raise ValueError("Inconsistent batch reservation")
        batch_item_id=bi.id
        operation="batch"
    existing=db.get(CardInstallmentFeeSnapshot,row.id,populate_existing=True)
    if existing is not None:
        if (existing.draft_id!=draft.id or existing.batch_item_id!=batch_item_id
                or existing.operation!=operation or existing.principal_minor!=row.amount_minor
                or existing.provider_cost_minor!=provider_cost_minor):
            raise ValueError("Conflicting frozen installment quote")
        return existing
    if (row.state!="reserved" or draft.state!="draft"
            or row.consent_version!=inspection["consent_version"]):
        raise ValueError("Installment binding unavailable")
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
        policy=IVeriPricingPolicy(recurring_percent=agreement.recurring_rate,batch_percent=agreement.batch_rate)
    fees=quote(operation,Decimal(row.amount_minor)/100,Decimal(provider_cost_minor)/100,policy=policy)
    rate=policy.batch_percent if operation=="batch" else policy.recurring_percent
    snapshot=CardInstallmentFeeSnapshot(installment_id=row.id,draft_id=draft.id,batch_item_id=batch_item_id,
        operation=operation,principal_minor=row.amount_minor,provider_cost_minor=provider_cost_minor,
        commission_minor=int(fees.commission*100),rate=str(rate),
        agreement_id=agreement.id if agreement else None,agreement_version=agreement.version if agreement else None)
    db.add(snapshot);db.flush()
    return snapshot
