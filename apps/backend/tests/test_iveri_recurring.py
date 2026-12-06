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


def repayment_fixture(**changes):
    from providers.iveri.collection_planner import RepaymentFixture
    values=dict(merchant_id="merchant",customer_id="customer",currency="LSL",
        due_on=DAY,outstanding_minor=180000,installment_remaining_minor=100000,
        reserved_minor=0,mandate_remaining_minor=200000,requested_minor=100000)
    values.update(changes)
    return RepaymentFixture(**values)


def planned(repayment=None,m=None,**changes):
    from providers.iveri.collection_planner import plan_scheduled_repayment
    args=dict(today=DAY,expected_mandate_version=0,reference="repayment-1",trace="attempt-1")
    args.update(changes)
    result=plan_scheduled_repayment(IVeriTestConfig(CERT,APP),m or mandate(),
        repayment or repayment_fixture(),**args)
    assert not any((result.retry_authorized,result.execution_authorized,result.dispatch_enabled,
        result.posting_enabled,result.balance_known))
    assert result.source=="offline_fixture"
    return result


def test_scheduled_repayment_plan_caps_and_permission():
    full=planned()
    assert full.outcome=="offline_plan_prepared" and full.planned_minor==100000
    assert full.request["Transaction"]["Amount"]=="100000"
    assert full.request["Transaction"]["Mode"]=="Test"
    assert full.request["Transaction"]["CardHolderPresence"]=="MIT,Recurring,SecureChannel"
    for cap in ("outstanding_minor","installment_remaining_minor","mandate_remaining_minor"):
        blocked=planned(repayment_fixture(**{cap:25000}))
        assert blocked.outcome=="amount_change_requires_permission" and blocked.request is None
        partial=planned(repayment_fixture(partial_amount_allowed=True,**{cap:25000}))
        assert partial.planned_minor==25000 and partial.request["Transaction"]["Amount"]=="25000"
    capped=planned(repayment_fixture(partial_amount_allowed=True),replace(mandate(),maximum_amount=Decimal("100")))
    assert capped.planned_minor==10000


@pytest.mark.parametrize("changes,outcome",[
    ({"outstanding_minor":0},"nothing_due"),
    ({"installment_remaining_minor":0},"nothing_due"),
    ({"mandate_remaining_minor":0},"mandate_limit_reached"),
    ({"reserved_minor":1},"reconcile_original"),
    ({"prior_attempt":"pending"},"reconcile_original"),
    ({"prior_attempt":"unknown"},"reconcile_original"),
    ({"prior_attempt":"reported_approved"},"reconcile_original"),
    ({"prior_attempt":"declined"},"retry_not_authorized"),
    ({"prior_attempt":"reconciled_unpaid"},"retry_not_authorized"),
    ({"prior_attempt":"reconciled_paid"},"refresh_loan_balance"),
])
def test_scheduled_repayment_blocks_unsafe_attempts(changes,outcome):
    result=planned(repayment_fixture(**changes))
    assert result.outcome==outcome and result.planned_minor==0 and result.request is None


def test_scheduled_repayment_mandate_and_due_date():
    assert planned(m=replace(mandate(),revoked=True)).outcome=="mandate_unavailable"
    assert planned(expected_mandate_version=1).outcome=="mandate_unavailable"
    assert planned(today=date(2027,2,1)).outcome=="outside_authorized_schedule"
    with pytest.raises(ValueError):
        planned(repayment_fixture(customer_id="another-customer"))
    with pytest.raises(ValueError):
        planned(trace="repayment-1")


@pytest.mark.parametrize("changes",[
    {"requested_minor":0},{"requested_minor":True},{"outstanding_minor":-1},
    {"reserved_minor":1.5},{"mandate_remaining_minor":10000000000},
    {"partial_amount_allowed":"yes"},{"prior_attempt":"try_again"}
])
def test_scheduled_repayment_rejects_invalid_values(changes):
    with pytest.raises(ValueError):
        repayment_fixture(**changes)


@pytest.mark.parametrize("cap",["outstanding_minor","installment_remaining_minor","mandate_remaining_minor","transaction_limit_minor"])
def test_shared_bounded_collection_amount_caps(cap):
    from providers.iveri.collection_planner import bounded_collection_amount
    terms=dict(requested_minor=5000,outstanding_minor=6000,installment_remaining_minor=6000,
        mandate_remaining_minor=6000,transaction_limit_minor=6000,partial_amount_allowed=False)
    terms[cap]=3500
    assert bounded_collection_amount(**terms)==("amount_change_requires_permission",0)
    assert bounded_collection_amount(**{**terms,"partial_amount_allowed":True})==("amount_prepared",3500)


@pytest.mark.parametrize("change",[
    {"requested_minor":0},{"requested_minor":True},{"outstanding_minor":-1},
    {"installment_remaining_minor":1.5},{"mandate_remaining_minor":10000000000},
    {"transaction_limit_minor":False},{"partial_amount_allowed":"true"}])
def test_shared_bounded_collection_amount_strict_inputs(change):
    from providers.iveri.collection_planner import bounded_collection_amount
    terms=dict(requested_minor=5000,outstanding_minor=6000,installment_remaining_minor=6000,
        mandate_remaining_minor=6000,transaction_limit_minor=6000,partial_amount_allowed=False)
    with pytest.raises(ValueError):
        bounded_collection_amount(**{**terms,**change})


def test_payfac_collection_composition():
    from providers.iveri.payfac import SubmerchantFixture
    from providers.iveri.payfac_collection import plan_payfac_repayment
    profile = SubmerchantFixture("merchant", APP, "TEST-COMPANY", "Company",
        "Maseru", "Maseru", "100", "Main Road", "6012", rehearsal_enabled=True)
    config = IVeriTestConfig(CERT, APP)
    terms = dict(today=DAY, expected_mandate_version=0,
                 reference="repayment-1", trace="attempt-1")
    decision = plan_payfac_repayment(config, profile, mandate(),
        repayment_fixture(partial_amount_allowed=True, outstanding_minor=25000), **terms)
    assert decision.planned_minor == 25000
    assert decision.request["Transaction"]["MerchantSubID"] == "TEST-COMPANY"
    assert decision.request["Transaction"]["Amount"] == "25000"
    assert not any((decision.execution_authorized, decision.dispatch_enabled,
                    decision.posting_enabled, decision.retry_authorized))
    blocked = plan_payfac_repayment(config, profile, mandate(),
        repayment_fixture(prior_attempt="unknown"), **terms)
    assert blocked.request is None and blocked.outcome == "reconcile_original"
    for invalid in (replace(profile, merchant_id="other"),
                    replace(profile, suspended=True),
                    replace(profile, rehearsal_enabled=False),
                    replace(profile, application_id=INITIAL)):
        with pytest.raises(ValueError):
            plan_payfac_repayment(config, invalid, mandate(), repayment_fixture(), **terms)
