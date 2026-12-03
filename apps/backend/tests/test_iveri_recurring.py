from dataclasses import replace
from datetime import date
from decimal import Decimal
import pytest

from providers.iveri.cards import CardToken
from providers.iveri.config import IVeriTestConfig
from providers.iveri.recurring import MandateFixture, build_recurring_fixture, advance_fixture_chain

CERT = "11111111-1111-4111-8111-111111111111"
APP = "22222222-2222-4222-8222-222222222222"
TOKEN = "33333333-3333-4333-8333-333333333333"
NEXT = "44444444-4444-4444-8444-444444444444"
INITIAL = "55555555-5555-4555-8555-555555555555"
DAY = date(2027, 1, 31)


def mandate():
    return MandateFixture("merchant", "customer", "fixture-consent", INITIAL, APP,
                          CardToken(TOKEN, "4242........4242", "1229"), "LSL",
                          Decimal("1500"), DAY, date(2027, 12, 31), (DAY,),
                          frozenset({"scheduled", "unscheduled_recurring", "ad_hoc"}))


def request(m=None, **overrides):
    args = dict(merchant_id="merchant", customer_id="customer", amount=Decimal("1500"),
                currency="LSL", due_on=DAY, today=DAY, kind="scheduled",
                reference="repayment-1", trace="attempt-1")
    args.update(overrides)
    return build_recurring_fixture(IVeriTestConfig(CERT, APP), m or mandate(), **args)


@pytest.mark.parametrize("kind,indicator", [
    ("scheduled", "MIT,Recurring,SecureChannel"),
    ("unscheduled_recurring", "MIT,COF,Recurring,SecureChannel"),
    ("ad_hoc", "MIT,COF,SecureChannel"),
])
def test_indicators(kind, indicator):
    assert request(kind=kind)["Transaction"]["CardHolderPresence"] == indicator


@pytest.mark.parametrize("kwargs", [
    {"merchant_id": "other"}, {"customer_id": "other"},
    {"amount": Decimal("1500.01")}, {"currency": "ZAR"},
    {"today": date(2027, 2, 1)}, {"kind": "invalid"},
])
def test_mandate_limits(kwargs):
    with pytest.raises(ValueError):
        request(**kwargs)


def test_revoked_and_unscheduled_denied():
    with pytest.raises(ValueError):
        request(replace(mandate(), revoked=True))
    with pytest.raises(ValueError):
        request(replace(mandate(), allowed_kinds=frozenset({"scheduled"})), kind="ad_hoc")


def test_token_chain_proposal():
    m = mandate()
    req = request(m)
    response = {"Version": "2.0", "Direction": "Response", "Transaction": {
        **req["Transaction"], "RequestID": CERT, "TransactionIndex": NEXT,
        "Result": {"Status": "0", "Code": "0"}}}
    updated = advance_fixture_chain(m, expected_version=0, request=req, response=response)
    assert updated.version == 1
    assert updated.token.transaction_index == "{" + NEXT + "}"
    with pytest.raises(ValueError):
        advance_fixture_chain(updated, expected_version=0, request=req, response=response)
    response["Transaction"]["Result"] = {"Status": "-1", "Code": "1"}
    with pytest.raises(ValueError):
        advance_fixture_chain(m, expected_version=0, request=req, response=response)
