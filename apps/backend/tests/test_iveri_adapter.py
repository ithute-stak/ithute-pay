from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
import pytest

from providers.iveri.adapter import OfflineCardAdapter
from providers.iveri.cards import CardToken
from providers.iveri.config import IVeriTestConfig
from integrations.registry import PROVIDER_BUILDERS

CERT = "11111111-1111-4111-8111-111111111111"
APP = "22222222-2222-4222-8222-222222222222"
TOKEN = "33333333-3333-4333-8333-333333333333"
NEXT = "44444444-4444-4444-8444-444444444444"


def adapter():
    return OfflineCardAdapter(IVeriTestConfig(CERT, APP), merchant_id="m1", application_id="a1")


def prepare(a, **changes):
    args = dict(merchant_id="m1", application_id="a1", source_id="p1",
                token=CardToken(TOKEN, "4242........4242", "1229"), amount=Decimal("2000"),
                provider_cost=Decimal("30"), reference="order-1", trace="attempt-1",
                as_of=datetime(2026, 12, 3, tzinfo=timezone.utc))
    args.update(changes)
    return a.prepare(**args)


def response(p):
    return {"Version": "2.0", "Direction": "Response", "Transaction": {
        **p.request["Transaction"], "RequestID": CERT, "TransactionIndex": NEXT,
        "Result": {"Status": "0", "Code": "0"}}}


def test_end_to_end_offline_composition():
    a = adapter()
    p = prepare(a)
    evidence = a.inspect_fixture(p, response(p))
    assert evidence.outcome == "unverified_fixture_approval"
    assert evidence.response_decision.category == "reported_approval"
    assert not evidence.response_decision.retry_authorized
    assert p.pricing.fees.commission == Decimal("20")
    assert evidence.journal_preview.lines[0].debit == Decimal("20")
    assert not p.dispatch_enabled and not evidence.posting_enabled
    assert not evidence.journal_preview.posting_enabled
    assert set(PROVIDER_BUILDERS) == {"mpesa"}


@pytest.mark.parametrize("changes", [{"merchant_id": "other"}, {"application_id": "other"}])
def test_scope(changes):
    with pytest.raises(ValueError):
        prepare(adapter(), **changes)


def test_decline_and_mismatch_do_not_generate_journal():
    a = adapter()
    p = prepare(a)
    r = response(p)
    r["Transaction"]["Result"] = {"Status": "-1", "Code": "4"}
    review=a.inspect_fixture(p,r)
    assert review.journal_preview is None
    assert review.response_decision.category=="denied_reason_unconfirmed"
    assert not review.response_decision.balance_known
    r = response(p)
    r["Transaction"]["Amount"] = "1"
    review=a.inspect_fixture(p,r)
    assert review.journal_preview is None
    assert review.response_decision.category=="unknown_outcome"
    assert review.response_decision.reconciliation_required
    with pytest.raises(ValueError):
        a.inspect_fixture(replace(p, dispatch_enabled=True), response(p))


def test_tampered_plan_rejected():
    a = adapter()
    p = prepare(a)
    p.request["Transaction"]["Amount"] = "1"
    with pytest.raises(ValueError):
        a.inspect_fixture(p, response(p))
