from dataclasses import replace
from datetime import datetime, timezone, timedelta
from decimal import Decimal
import pytest

from providers.iveri.commercial import AgreementFixture, price_collection
from providers.iveri.pricing import IVeriPricingPolicy

NOW = datetime(2026, 12, 3, tzinfo=timezone.utc)
AGREEMENT = AgreementFixture("merchant", "a1", 1, "approved", NOW,
    IVeriPricingPolicy(card_collection_percent=Decimal("0.6")), "reviewer", NOW)


def price(agreements=(), operation="card_collection"):
    return price_collection(merchant_id="merchant", operation=operation,
        amount=Decimal("2000"), provider_cost=Decimal("30"), as_of=NOW,
        agreements=agreements)


def test_default_and_negotiated_quote():
    assert price().fees.commission == Decimal("20")
    q = price((AGREEMENT,))
    assert q.fees.commission == Decimal("12")
    assert q.fees.merchant_net == Decimal("1958")
    assert q.agreement_version == 1
    assert q.agreement_id == "a1"
    assert not q.posting_enabled
    assert price((AGREEMENT,), "refund").fees.commission == Decimal("5")


def test_future_draft_and_retired_not_selected():
    for a in (replace(AGREEMENT, effective_at=NOW+timedelta(days=1)),
              replace(AGREEMENT, status="draft"), replace(AGREEMENT, status="retired")):
        assert price((a,)).agreement_id is None


def test_scope_and_approval():
    with pytest.raises(ValueError):
        price((replace(AGREEMENT, merchant_id="other"),))
    with pytest.raises(ValueError):
        replace(AGREEMENT, provider="mpesa")
    with pytest.raises(ValueError):
        replace(AGREEMENT, approved_by=None)


def test_conflicting_versions():
    with pytest.raises(ValueError):
        price((AGREEMENT, AGREEMENT))
    with pytest.raises(ValueError):
        price((AGREEMENT, replace(AGREEMENT, version=2)))
