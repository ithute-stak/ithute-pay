from datetime import date, timedelta
from decimal import Decimal
import pytest

from providers.iveri.config import IVeriTestConfig
from providers.iveri.payment_links import build_link_plan, inspect_link_response

TODAY = date(2026, 12, 3)
HOST = "checkout.example"
CONFIG = IVeriTestConfig("11111111-1111-4111-8111-111111111111",
                         "22222222-2222-4222-8222-222222222222")


def plan(**kwargs):
    args = dict(merchant_id="merchant-1", amount=Decimal("2000"),
                reference="invoice-1", cardholder_name="Synthetic Customer",
                description="Invoice payment", today=TODAY,
                expires_on=TODAY + timedelta(days=7), provider_cost=Decimal("30"))
    args.update(kwargs)
    return build_link_plan(CONFIG, **args)


def response(p, url="https://checkout.example/pay/test"):
    return {"Version": "2.0", "Direction": "Response", "Enquiry": {
        **p.request["Enquiry"], "Result": {"Status": "0", "Code": "0"},
        "TransactionUrl": url}}


def test_divert_request_contract():
    p = plan()
    enquiry = p.request["Enquiry"]
    assert enquiry["Command"] == "RequestForDebit"
    assert enquiry["CreateTransactionUrl"] is True
    assert enquiry["Mode"] == "Test"
    assert enquiry["Amount"] == "200000"
    assert enquiry["RequestExpiryDate"] == "20261210"
    assert p.fees.commission == Decimal("20")
    assert not p.dispatch_enabled
    assert "CardholderEmail" not in enquiry
    assert "PAN" not in enquiry


@pytest.mark.parametrize("url", [
    "https://checkout.example/pay\x00", "https://checkout.example/pay\x7f",
    "https://checkout.example:/pay", "https://checkout.example:0443/pay",
    "http://checkout.example/pay", "https://checkout.example.attacker.example/pay",
    "https://checkout.example@attacker.example/pay", "https://checkout.example:444/pay",
    "https://checkout.example/pay#fragment", "https://checkout.example\\@evil.example/pay",
])
def test_bad_link_rejected(url):
    p = plan()
    assert inspect_link_response(p, response(p, url), approved_host=HOST,
                                 today=TODAY).outcome == "review_required"


def test_candidate_never_means_paid():
    p = plan()
    evidence = inspect_link_response(p, response(p), approved_host=HOST, today=TODAY)
    assert evidence.outcome == "unverified_link_candidate"
    assert evidence.candidate_url not in repr(evidence)
    bad = response(p)
    bad["Enquiry"]["Amount"] = "1"
    assert inspect_link_response(p, bad, approved_host=HOST, today=TODAY).outcome == "review_required"


def test_expiry():
    p = plan()
    assert inspect_link_response(p, response(p), approved_host=HOST,
                                 today=p.expires_on).outcome == "expired"
    with pytest.raises(ValueError):
        plan(expires_on=TODAY)
