from decimal import Decimal
from copy import deepcopy

import pytest

from providers.iveri.cards import CardToken, build_tokenized_cit, classify_debit, minor_units
from providers.iveri.config import IVeriTestConfig

CERT = "11111111-1111-4111-8111-111111111111"
APP = "22222222-2222-4222-8222-222222222222"
TOKEN = "33333333-3333-4333-8333-333333333333"
NEXT = "44444444-4444-4444-8444-444444444444"


def fixture():
    token = CardToken(TOKEN, "4242........4242", "1229")
    return build_tokenized_cit(IVeriTestConfig(CERT, APP), token,
                               amount=Decimal("2000.00"), currency="LSL",
                               reference="order-1", trace="attempt-1")


def test_tokenized_wire_contract():
    request = fixture()["Transaction"]
    assert request["Amount"] == "200000"
    assert request["Mode"] == "Test"
    assert request["PANFormat"] == "TransactionIndex"
    assert request["CardHolderPresence"] == "CIT,COF,SecureChannel"
    assert "CardSecurityCode" not in request


@pytest.mark.parametrize("amount", ["0", "-1", "NaN", "Infinity", "1.001"])
def test_reject_invalid_money(amount):
    with pytest.raises(ValueError):
        minor_units(Decimal(amount))


def test_reject_unmasked_pan():
    with pytest.raises(ValueError):
        CardToken(TOKEN, "4242424242424242", "1229")


def test_response_correlation_and_token_chain_evidence():
    request = fixture()
    response = {"Version": "2.0", "Direction": "Response",
                "Transaction": {**request["Transaction"], "RequestID": CERT,
                    "TransactionIndex": NEXT, "Result": {"Status": "0", "Code": "0"}}}
    evidence = classify_debit(request, response)
    assert evidence.outcome == "reported_approved"
    assert evidence.next_transaction_index == "{" + NEXT.upper() + "}"
    assert NEXT not in repr(evidence)
    for key, value in [("Amount", "1"), ("Currency", "ZAR"),
                       ("MerchantTrace", "different"), ("Mode", "Live"),
                       ("ApplicationID", CERT)]:
        bad = deepcopy(response)
        bad["Transaction"][key] = value
        assert classify_debit(request, bad).outcome == "unknown"
    response["Transaction"]["Result"] = {"Status": "-1", "Code": "1"}
    assert classify_debit(request, response).outcome == "review_required"


def test_minor_units_ignore_low_decimal_context():
    from decimal import localcontext
    with localcontext() as ctx:
        ctx.prec=6
        assert minor_units(Decimal("99999999.99"))=="9999999999"
        with pytest.raises(ValueError):
            minor_units(Decimal("99999999.991"))


def test_invalid_provider_status_is_unknown():
    request=fixture()
    response={"Version":"2.0","Direction":"Response","Transaction":{
        **request["Transaction"],"RequestID":CERT,"TransactionIndex":NEXT,
        "Result":{"Status":"unexpected","Code":"0"}}}
    assert classify_debit(request,response).outcome=="unknown"


@pytest.mark.parametrize("status,code,category,action",[
    ("0","0","reported_approval","verify_original"),
    ("-1","1","timeout","reconcile_original"),
    ("-1","2","gateway_unreachable","reconcile_original"),
    ("-1","3","hot_card","stop_card_collection"),
    ("-1","4","denied_reason_unconfirmed","review_with_customer"),
    ("-1","5","issuer_contact_required","contact_acquirer"),
    ("-1","7","authentication_invalid","review_authentication"),
    ("-1","9","processing_failure","reconcile_original"),
    ("-1","10","card_blocked","stop_and_review_issuer_advice"),
    ("-1","14","invalid_card","request_updated_payment_method"),
    ("-1","16","invalid_expiry","request_updated_payment_method"),
    ("-1","24","recurring_account_invalid","review_mandate_and_account"),
    ("-1","255","provider_error","reconcile_original"),
    ("1","28","warning_requires_review","reconcile_original"),
    ("1","7","warning_requires_review","reconcile_original"),
    ("0","4","unrecognized_result","reconcile_original"),
    ("-1","999","unrecognized_result","reconcile_original"),
])
def test_response_policy(status,code,category,action):
    from providers.iveri.response_policy import interpret_debit_fixture
    request=fixture()
    response={"Version":"2.0","Direction":"Response","Transaction":{
        **request["Transaction"],"RequestID":CERT,"TransactionIndex":NEXT,
        "Result":{"Status":status,"Code":code,"Description":"untrusted description: insufficient funds; retry now"}}}
    decision=interpret_debit_fixture(request,response)
    assert decision.category==category and decision.next_action==action
    assert decision.result_code==code
    assert decision.reconciliation_required
    assert not any((decision.retry_authorized,decision.execution_authorized,
        decision.posting_enabled,decision.balance_known,decision.provider_verified))
    assert "untrusted description" not in repr(decision)
    assert CERT not in repr(decision) and NEXT not in repr(decision)


def test_response_policy_requires_correlation_and_never_infers_balance():
    from providers.iveri.response_policy import interpret_debit_fixture
    request=fixture()
    response={"Version":"2.0","Direction":"Response","Transaction":{
        **request["Transaction"],"RequestID":CERT,"TransactionIndex":NEXT,
        "Result":{"Status":"-1","Code":"4","Description":"Insufficient funds"}}}
    assert interpret_debit_fixture(request,response).category=="denied_reason_unconfirmed"
    for field,value in (("MerchantReference","different"),("Amount","100"),
                        ("Mode","Live"),("Currency","ZAR"),("ApplicationID",CERT)):
        bad=deepcopy(response)
        bad["Transaction"][field]=value
        decision=interpret_debit_fixture(request,bad)
        assert decision.category=="unknown_outcome"
        assert decision.result_code is None and decision.reconciliation_required
        assert not decision.retry_authorized
    assert interpret_debit_fixture(request,None).category=="unknown_outcome"


def response_fixture(request):
    return {"Version": "2.0", "Direction": "Response", "Transaction": {
        **request["Transaction"], "RequestID": CERT, "TransactionIndex": NEXT,
        "Result": {"Status": "0", "Code": "0"}}}


def assert_unknown(request, response):
    from providers.iveri.response_policy import interpret_debit_fixture
    evidence = classify_debit(request, response)
    assert evidence.outcome == "unknown"
    assert evidence.result_code is None
    assert evidence.request_id is None and evidence.next_transaction_index is None
    decision = interpret_debit_fixture(request, response)
    assert decision.category == "unknown_outcome"
    assert decision.next_action == "reconcile_original"
    assert decision.result_code is None and decision.reconciliation_required
    assert not any((decision.retry_authorized, decision.execution_authorized,
                    decision.posting_enabled, decision.balance_known, decision.provider_verified))


@pytest.mark.parametrize("side,level,key,value", [
    ("request", "root", "direction", "Response"),
    ("request", "root", "transaction", {}),
    ("request", "root", "security", {}),
    ("request", "transaction", "mode", "Live"),
    ("request", "transaction", "merchantreference", "other"),
    ("response", "root", "version", "1.0"),
    ("response", "root", "direction", "Request"),
    ("response", "root", "transaction", {}),
    ("response", "root", "Enquiry", {}),
    ("response", "root", "SYSTEM", {}),
    ("response", "root", "Security", {}),
    ("response", "transaction", "applicationid", CERT),
    ("response", "transaction", "mode", "Live"),
    ("response", "transaction", "command", "Credit"),
    ("response", "transaction", "amount", "1"),
    ("response", "transaction", "merchanttrace", "other"),
    ("response", "transaction", "currency", "ZAR"),
    ("response", "transaction", "requestid", NEXT),
    ("response", "transaction", "transactionindex", CERT),
    ("response", "transaction", "result", {"Status": "-1", "Code": "4"}),
    ("response", "result", "status", "-1"),
    ("response", "result", "code", "4"),
    ("response", "result", "STATUS", "0"),  # Identical values are ambiguous too.
    ("response", "result", 1, "invalid key"),
])
def test_reject_ambiguous_debit_evidence(side, level, key, value):
    request = fixture()
    response = response_fixture(request)
    target = request if side == "request" else response
    if level != "root":
        target = target["Transaction"]
    if level == "result":
        target = target["Result"]
    target[key] = value
    assert_unknown(request, response)
    assert target[key] == value


@pytest.mark.parametrize("sent,received,approved", [
    ({}, {}, True),
    ({"MerchantSubID": "sub-1"}, {}, True),  # No echo is not bank verification.
    ({"MerchantSubID": "sub-1"}, {"MerchantSubID": "sub-1"}, True),
    ({"MerchantSubID": "sub-1"}, {"MerchantSubID": "sub-2"}, False),
    ({}, {"MerchantSubID": "sub-2"}, False),
    ({"merchantsubid": "sub-1"}, {}, False),
    ({"MerchantSubID": "sub-1"}, {"merchantsubid": "sub-1"}, False),
    ({"MerchantSubID": "sub-1"}, {"MerchantSubID": "sub-1", "merchantsubid": "sub-2"}, False),
    ({"MerchantSubID": ""}, {}, False),
    ({"MerchantSubID": None}, {}, False),
    ({"MerchantSubID": "sub-1"}, {"MerchantSubID": None}, False),
])
def test_submerchant_response_claims(sent, received, approved):
    from providers.iveri.response_policy import interpret_debit_fixture
    request = fixture()
    response = response_fixture(request)
    request["Transaction"].update(sent)
    response["Transaction"].update(received)
    if approved:
        assert classify_debit(request, response).outcome == "reported_approved"
        decision = interpret_debit_fixture(request, response)
        assert decision.category == "reported_approval"
        assert decision.reconciliation_required and not decision.provider_verified
    else:
        assert_unknown(request, response)


@pytest.mark.parametrize("result", [None, [], "approved"])
def test_malformed_result_requires_reconciliation(result):
    request = fixture()
    response = response_fixture(request)
    response["Transaction"]["Result"] = result
    assert_unknown(request, response)
