"""Internal synthetic POS quotations. No revenue posting or dispatch."""
from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import select
from database.models import Merchant, CardPOSSale
from database.models.card_pos import CardPOSFeeSnapshot
from database.models.iveri import IVeriAgreement
from providers.iveri.pricing import IVeriPricingPolicy, quote
from .collection_drafts import _scope
from .payment_tokens import _revision
from .card_pos import _owned


def freeze_pos_fee(db, *, merchant_id, application_id, terminal_id, sale_id, provider_cost_minor):
    if type(provider_cost_minor) is not int or not 0<=provider_cost_minor<=9999999999:
        raise ValueError("Invalid synthetic provider cost")
    if db.scalar(_scope(merchant_id,application_id)) is None:
        raise ValueError("Unavailable test application")
    merchant=db.scalar(select(Merchant).where(Merchant.id==merchant_id,
        Merchant.status=="active").with_for_update().execution_options(populate_existing=True))
    if merchant is None:
        raise ValueError("Unavailable merchant")
    # Match sale preparation's configuration-before-terminal lock order.
    revision,_=_revision(db,merchant_id,application_id)
    terminal=_owned(db,merchant_id,application_id,terminal_id)
    sale=db.scalar(select(CardPOSSale).where(CardPOSSale.id==sale_id,
        CardPOSSale.terminal_id==terminal.id).with_for_update().execution_options(populate_existing=True))
    if sale is None:
        raise ValueError("Unavailable sale")
    existing=db.get(CardPOSFeeSnapshot,sale.id,populate_existing=True)
    if existing is not None:
        if existing.principal_minor!=sale.amount_minor or existing.provider_cost_minor!=provider_cost_minor:
            raise ValueError("Conflicting frozen POS quote")
        return existing
    if (terminal.state!="fixture" or sale.state!="blocked" or sale.terminal_version!=terminal.version
            or sale.credential_revision!=revision or terminal.credential_revision!=revision):
        raise ValueError("Unavailable POS binding")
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
        policy=IVeriPricingPolicy(pos_percent=agreement.pos_rate)
    fees=quote("pos",Decimal(sale.amount_minor)/100,Decimal(provider_cost_minor)/100,policy=policy)
    row=CardPOSFeeSnapshot(sale_id=sale.id,principal_minor=sale.amount_minor,
        provider_cost_minor=provider_cost_minor,commission_minor=int(fees.commission*100),
        agreement_id=agreement.id if agreement else None,agreement_version=agreement.version if agreement else None)
    db.add(row);db.flush()
    return row


def fee_payload(row):
    return {"sale_id":row.sale_id,"principal_minor":row.principal_minor,
        "provider_cost_minor":row.provider_cost_minor,"commission_minor":row.commission_minor,
        "merchant_net_minor":row.principal_minor-row.provider_cost_minor-row.commission_minor,
        "currency":"LSL","source":"offline_fixture","posting_enabled":False,"execution_authorized":False}
