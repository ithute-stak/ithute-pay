from dataclasses import replace
from decimal import Decimal
import pytest

from providers.iveri.config import IVeriTestConfig
from providers.iveri.refunds import OriginalFixture, plan_refund, plan_authorisation_reversal, plan_void

CERT = "11111111-1111-4111-8111-111111111111"
APP = "22222222-2222-4222-8222-222222222222"
TOKEN = "33333333-3333-4333-8333-333333333333"
REQUEST = "44444444-4444-4444-8444-444444444444"
CONFIG = IVeriTestConfig(CERT, APP)
ORIGINAL = OriginalFixture("merchant", APP, TOKEN, REQUEST, "original-trace", "LSL", Decimal("1500"), "captured")


def refund(original=ORIGINAL, **kwargs):
    args = dict(merchant_id="merchant", amount=Decimal("500"), provider_cost=Decimal("2"),
                reference="refund-1", trace="refund-trace")
    args.update(kwargs)
    return plan_refund(CONFIG, original, **args)


def test_linked_refund_full_principal_and_separate_fee():
    result = refund()
    assert result.request["Transaction"]["Command"] == "Credit"
    assert result.request["Transaction"]["Amount"] == "50000"
    assert result.request["Transaction"]["TransactionIndex"] == "{" + TOKEN + "}"
    assert result.fees.commission == Decimal("5")
    assert result.fees.total_fee == Decimal("7")
    assert result.fees.merchant_net is None
    assert not result.dispatch_enabled


@pytest.mark.parametrize("amount", ["0", "-1", "1500.01", "1.001"])
def test_invalid_refund_amount(amount):
    with pytest.raises(ValueError):
        refund(amount=Decimal(amount))


def test_pending_refunds_reduce_available_amount():
    original = replace(ORIGINAL, refunded=Decimal("700"), pending_refunds=Decimal("400"))
    with pytest.raises(ValueError):
        refund(original)
    assert refund(original, amount=Decimal("400")).fees.amount == Decimal("400")


def test_merchant_scope_and_trace():
    for args in ({"merchant_id": "other"}, {"trace": "original-trace"}):
        with pytest.raises(ValueError):
            refund(**args)
    with pytest.raises(ValueError):
        refund(replace(ORIGINAL, state="authorized"))


def test_reversal_releases_authorization_only():
    with pytest.raises(ValueError):
        plan_authorisation_reversal(CONFIG, ORIGINAL, merchant_id="merchant")
    plan = plan_authorisation_reversal(CONFIG, replace(ORIGINAL, state="authorized"), merchant_id="merchant")
    assert plan.request["Transaction"]["Command"] == "AuthorisationReversal"
    assert plan.fees is None


def test_void_targets_original_request():
    plan = plan_void(CONFIG, ORIGINAL, merchant_id="merchant")
    assert plan.request["Transaction"]["OriginalRequestID"] == "{" + REQUEST + "}"
    assert plan.request["Transaction"]["Command"] == "Void"
    with pytest.raises(ValueError):
        plan_void(CONFIG, replace(ORIGINAL, pending_refunds=Decimal("1")), merchant_id="merchant")
