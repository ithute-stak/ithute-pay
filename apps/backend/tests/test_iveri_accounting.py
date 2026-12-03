from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
import pytest

from providers.iveri.commercial import price_collection
from providers.iveri.accounting import preview_collection
from services.ledger import ACCOUNT_DEFINITIONS


def priced(operation="card_collection"):
    return price_collection(merchant_id="merchant", operation=operation,
        amount=Decimal("2000"), provider_cost=Decimal("30"),
        as_of=datetime(2026, 12, 3, tzinfo=timezone.utc))


def preview(mode, pricing=None):
    return preview_collection(pricing or priced(), merchant_id="merchant",
                              source_id="payment-1", mode=mode)


def test_direct_only_books_commission_receivable_preview():
    result = preview("provider_direct")
    assert [(l.account, l.debit, l.credit) for l in result.lines] == [
        ("gateway_fee_receivable", Decimal("20"), Decimal("0")),
        ("gateway_fee_revenue", Decimal("0"), Decimal("20"))]
    assert not result.posting_enabled


def test_custody_net_provider_cost_and_merchant_liability():
    result = preview("payfac_custody")
    assert [(l.account, l.debit, l.credit) for l in result.lines] == [
        ("provider_clearing", Decimal("1970"), Decimal("0")),
        ("merchant_payable", Decimal("0"), Decimal("1950")),
        ("gateway_fee_revenue", Decimal("0"), Decimal("20"))]
    assert all(l.account in ACCOUNT_DEFINITIONS for l in result.lines)
    assert result.reference == preview("payfac_custody").reference


def test_reject_wrong_scope_and_tampered_quote():
    p = priced()
    for bad in (replace(p, merchant_id="other"), replace(p, provider="mpesa"),
                replace(p, fees=replace(p.fees, commission=Decimal("99"))),
                replace(p, posting_enabled=True), priced("refund")):
        with pytest.raises(ValueError):
            preview("provider_direct", bad)
    with pytest.raises(ValueError):
        preview("unknown")
