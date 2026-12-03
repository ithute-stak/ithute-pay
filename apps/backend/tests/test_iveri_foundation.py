from decimal import Decimal
import hashlib
import hmac

import pytest

from providers.iveri.pricing import IVeriPricingPolicy, quote
from providers.iveri.contracts import digest_token, test_envelope as build_test_envelope
from integrations.registry import PROVIDER_BUILDERS


@pytest.mark.parametrize("operation,commission", [
    ("card_collection", "20.00"), ("recurring", "20.00"),
    ("batch", "20.00"), ("pos", "15.00"), ("refund", "5.00"),
])
def test_approved_commissions(operation, commission):
    result = quote(operation, Decimal("2000"), Decimal("30"))
    assert result.commission == Decimal(commission)
    assert result.total_fee == Decimal("30") + Decimal(commission)
    assert result.merchant_net == (None if operation == "refund" else Decimal("2000") - result.total_fee)


def test_rounding_and_invalid_costs():
    assert quote("card_collection", Decimal("1.50"), Decimal("0")).commission == Decimal("0.02")
    for cost in (Decimal("-1"), Decimal("NaN"), Decimal("0.001"), Decimal("2000")):
        with pytest.raises(ValueError):
            quote("card_collection", Decimal("2000"), cost)


def test_live_and_absorbed_costs_are_blocked():
    with pytest.raises(ValueError):
        IVeriPricingPolicy(live_enabled=True)
    with pytest.raises(ValueError):
        IVeriPricingPolicy(pass_through_provider_cost=False)
    assert set(PROVIDER_BUILDERS) == {"mpesa"}


def test_enterprise_envelope_is_test_only():
    cert = "11111111-1111-4111-8111-111111111111"
    app = "22222222-2222-4222-8222-222222222222"
    result = build_test_envelope(cert, app, "Debit", {})
    assert result["Version"] == "2.0"
    assert result["ProductType"] == "Enterprise"
    assert result["ProductVersion"] == "WebAPI"
    assert result["Transaction"]["Mode"] == "Test"
    assert result["Transaction"]["ApplicationID"] == "{" + app + "}"
    for fields in ({"Mode": "Live"}, {"PAN": "1234"}, {"ApplicationID": cert}):
        with pytest.raises(ValueError):
            build_test_envelope(cert, app, "Debit", fields)


def test_digest_uses_exact_payload_bytes():
    body = b'{"Version":"2.0"}'
    expected = hmac.new(b"example-secret", b"1700000000/api/transactions" + body, hashlib.sha256).hexdigest()
    assert digest_token("example-secret", "1700000000", "/api/transactions", "", body) == expected
