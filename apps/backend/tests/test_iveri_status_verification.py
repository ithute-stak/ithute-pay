from datetime import datetime, timezone
from decimal import Decimal
import json
import httpx
import pytest
from providers.iveri.authentication import DigestCredentials
from providers.iveri.config import IVeriTestConfig
from providers.iveri.status_verification import rehearse_status

APP = "22222222-2222-4222-8222-222222222222"
REQ = "44444444-4444-4444-8444-444444444444"
CRED = DigestCredentials(IVeriTestConfig("11111111-1111-4111-8111-111111111111", APP), "fixture-secret")
ARGS = dict(reference="ref-1", trace="trace-1", amount=Decimal("2000"),
            now=datetime(2026,12,3,tzinfo=timezone.utc), expected_request_id=REQ)


def response(**changes):
    return {"Version":"2.0","Direction":"Response","Enquiry":{
        "ApplicationID":APP,"Command":"TransactionStatus","Mode":"Test",
        "OriginalMerchantReference":"ref-1","TransactionStatus":{
            "ApplicationID":APP,"Command":"Debit","MerchantReference":"ref-1",
            "MerchantTrace":"trace-1","Amount":"200000","Currency":"LSL",
            "RequestID":REQ,"Result":{"Status":"0","Code":"0"},**changes}}}


def run(handler):
    return rehearse_status(CRED, **ARGS, transport=httpx.MockTransport(handler))


def test_matching_fixture_is_not_payment_authority():
    calls = []
    def handler(request):
        calls.append(request)
        assert request.url.path == "/api/transactions"
        assert b"TransactionStatus" in request.content
        return httpx.Response(200,json=response())
    evidence = run(handler)
    assert evidence.outcome == "unverified_reported_approval"
    assert not evidence.posting_enabled and len(calls)==1


@pytest.mark.parametrize("changes", [{"Amount":"1"},{"MerchantTrace":"other"},
    {"Currency":"ZAR"},{"Command":"Credit"},{"Mode":"Live"},{"RequestID":APP}])
def test_reject_mismatch(changes):
    assert run(lambda r:httpx.Response(200,json=response(**changes))).outcome == "correlation_mismatch"


def test_timeout_does_not_retry():
    calls = []
    def handler(r):
        calls.append(r)
        raise httpx.ReadTimeout("fixture timeout")
    assert run(handler).outcome == "unknown"
    assert len(calls)==1


def test_ambiguous_and_oversized_responses():
    for raw in [b'{"Version":"2.0","Version":"2.0"}',b"x"*131073]:
        assert run(lambda r:httpx.Response(200,content=raw)).outcome == "unknown"
    assert run(lambda r:httpx.Response(302,headers={"Location":"https://example.com"})).outcome == "unknown"
    assert run(lambda r:httpx.Response(200,json=response(Result={"Status":"-1","Code":"255"}))).outcome == "review_required"


def test_real_transport_rejected():
    with pytest.raises(ValueError):
        rehearse_status(CRED, **ARGS, transport=httpx.HTTPTransport())


@pytest.mark.parametrize("level,key,value", [
    ("root", "direction", "Request"),
    ("root", "Transaction", {}),
    ("root", "security", {}),
    ("root", "SYSTEM", {}),
    ("enquiry", "mode", "Live"),
    ("enquiry", "transactionstatus", {}),
    ("transaction", "amount", "1"),
    ("transaction", "requestid", APP),
    ("result", "status", "-1"),
    ("result", "code", "4"),
])
def test_reject_ambiguous_status_evidence(level, key, value):
    payload=response()
    target=payload
    if level != "root":
        target=target["Enquiry"]
    if level in ("transaction", "result"):
        target=target["TransactionStatus"]
    if level == "result":
        target=target["Result"]
    target[key]=value
    evidence=run(lambda r:httpx.Response(200,json=payload))
    assert evidence.outcome=="unknown" and evidence.code is None
    assert evidence.request_id is None and not evidence.posting_enabled


def test_duplicate_nested_status_and_nonstandard_json():
    raw=json.dumps(response())
    for invalid in (raw.replace('"Status": "0"', '"Status": "-1", "Status": "0"'),
                    raw.replace('"Status": "0"', '"Status": "0", "Extra": NaN')):
        evidence=run(lambda r:httpx.Response(200,content=invalid.encode()))
        assert evidence.outcome=="unknown" and evidence.request_id is None
