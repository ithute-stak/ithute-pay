"""Resolve approved test agreements from trusted persistent records."""
from datetime import datetime, timezone
from sqlalchemy import select
from database.models import Merchant
from database.models.iveri import IVeriAgreement
from .commercial import AgreementFixture
from .pricing import IVeriPricingPolicy
from .pricing_store import freeze_fixture


def freeze_approved_test_pricing(db, *, merchant_id, application_id, draft_id, provider_cost):
    merchant = db.scalar(select(Merchant).where(Merchant.id == merchant_id,
        Merchant.status == "active").with_for_update())
    if merchant is None:
        raise ValueError("Unavailable merchant")
    rows = db.scalars(select(IVeriAgreement).where(
        IVeriAgreement.merchant_id == merchant_id, IVeriAgreement.status == "approved")).all()
    if len(rows) > 1:
        raise ValueError("Ambiguous approved agreements")
    agreements = ()
    if rows:
        row = rows[0]
        stamp = row.approved_at
        if stamp is None or not row.approved_by or row.approved_by == row.proposed_by:
            raise ValueError("Invalid approval evidence")
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        if stamp > datetime.now(timezone.utc):
            raise ValueError("Future approval evidence")
        agreements = (AgreementFixture(merchant_id,row.id,row.version,"approved",stamp,
            IVeriPricingPolicy(row.card_rate,row.recurring_rate,row.batch_rate,row.pos_rate,row.refund_fee),
            row.approved_by,stamp),)
    return freeze_fixture(db, merchant_id=merchant_id, application_id=application_id,
        draft_id=draft_id, provider_cost=provider_cost, as_of=datetime.now(timezone.utc), agreements=agreements)
