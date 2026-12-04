"""Freeze test collection quotes; never post financial entries."""
from decimal import Decimal
from datetime import datetime, timezone
import re
from sqlalchemy import select
from sqlalchemy.orm import Session
from database.models.iveri import IVeriTransactionDraft, IVeriPricingSnapshot
from .draft_service import _scope
from .commercial import price_collection, CommercialQuote
from .pricing import IVeriPricingPolicy, quote
from .accounting import preview_collection


def _draft(db, merchant_id, application_id, draft_id):
    row = db.scalar(select(IVeriTransactionDraft).where(
        IVeriTransactionDraft.id == draft_id,
        IVeriTransactionDraft.application_id == application_id,
        IVeriTransactionDraft.application_id.in_(_scope(merchant_id, application_id))
    ).with_for_update().execution_options(populate_existing=True))
    if row is None or row.state == "cancelled":
        raise ValueError("Unavailable test draft")
    return row


def freeze_fixture(db: Session, *, merchant_id: str, application_id: str, draft_id: str,
                   provider_cost: Decimal, as_of: datetime, agreements=()):
    draft = _draft(db, merchant_id, application_id, draft_id)
    existing = db.scalar(select(IVeriPricingSnapshot).where(IVeriPricingSnapshot.draft_id == draft.id).execution_options(populate_existing=True))
    if existing is not None:
        return existing
    if draft.state != "draft":
        raise ValueError("Pricing requires an unreviewed draft")
    priced = price_collection(merchant_id=merchant_id, operation="card_collection",
        amount=Decimal(draft.amount_minor)/100, provider_cost=provider_cost,
        as_of=as_of, agreements=agreements)
    rate = str(priced.policy.card_collection_percent)
    if len(rate) > 80 or (priced.agreement_id is not None and not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", priced.agreement_id)):
        raise ValueError("Unsupported snapshot identity or rate")
    row = IVeriPricingSnapshot(draft_id=draft.id, amount_minor=draft.amount_minor,
        provider_cost_minor=int(priced.fees.provider_cost*100),
        commission_minor=int(priced.fees.commission*100), rate=rate,
        agreement_id=priced.agreement_id, agreement_version=priced.agreement_version,
        source="offline_fixture")
    db.add(row)
    db.flush()
    return row


def frozen_preview(db: Session, *, merchant_id: str, application_id: str, draft_id: str):
    draft = _draft(db, merchant_id, application_id, draft_id)
    row = db.scalar(select(IVeriPricingSnapshot).where(IVeriPricingSnapshot.draft_id == draft.id).execution_options(populate_existing=True))
    if row is None or row.amount_minor != draft.amount_minor or row.source != "offline_fixture":
        raise ValueError("Consistent frozen pricing required")
    policy = IVeriPricingPolicy(card_collection_percent=Decimal(row.rate))
    fees = quote("card_collection", Decimal(row.amount_minor)/100,
                 Decimal(row.provider_cost_minor)/100, policy=policy)
    if fees.commission*100 != row.commission_minor:
        raise ValueError("Inconsistent stored commission")
    timestamp = row.created_at
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    commercial = CommercialQuote(merchant_id,row.agreement_id,row.agreement_version,timestamp,fees,policy)
    return preview_collection(commercial, merchant_id=merchant_id, source_id=draft.id, mode="provider_direct")
