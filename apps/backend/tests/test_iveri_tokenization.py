import json
from datetime import date
import httpx
import pytest

from providers.iveri import tokenization as adapter
from providers.iveri.config import IVeriTestConfig
from providers.iveri.cards import build_tokenized_cit
from decimal import Decimal

APP = "22222222-2222-4222-8222-222222222222"
TOKEN = "33333333-3333-4333-8333-333333333333"
REQ = "44444444-4444-4444-8444-444444444444"
CONFIG = IVeriTestConfig("11111111-1111-4111-8111-111111111111", APP)
TODAY = date(2026, 12, 5)
EXPIRY = "1229"


@pytest.mark.parametrize("scenario,expected", [
    ("success", "reported_test_token"), ("declined", "review_required"),
    ("wrong_application", "correlation_mismatch"), ("live", "correlation_mismatch"),
    ("wrong_pan", "correlation_mismatch"), ("wrong_expiry", "correlation_mismatch"),
    ("zero_token", "response_review_required"), ("zero_request", "response_review_required"),
    ("duplicate", "response_review_required"), ("large", "response_review_required"),
    ("compressed", "response_review_required"), ("redirect", "http_review_required"),
    ("timeout", "transport_unavailable"), ("consumed", "transport_unavailable"),
])
def test_pantoken_response(scenario, expected):
    seen = []
    def handler(request):
        seen.append(request)
        assert request.method == "POST"
        assert str(request.url) == "https://portal.nedsecure.co.za/api/transactions"
        assert set(json.loads(request.content)) == {"Version", "CertificateID", "ProductType", "ProductVersion", "Direction", "Enquiry"}
        enquiry = json.loads(request.content)["Enquiry"]
        assert enquiry == {"ApplicationID": "{" + APP.upper() + "}", "Command": "PANToken",
                           "Mode": "Test", "ExpiryDate": EXPIRY, "PAN": adapter._TEST_PAN}
        if scenario == "timeout":
            raise httpx.ReadTimeout("private error")
        if scenario == "consumed":
            return httpx.Response(200, content=b"already consumed")
        if scenario == "redirect":
            return httpx.Response(302, headers={"Location": "https://example.invalid"})
        if scenario == "duplicate":
            return httpx.Response(200, stream=httpx.ByteStream(b'{"Version":"2.0","Version":"2.0"}'))
        if scenario == "large":
            return httpx.Response(200, stream=httpx.ByteStream(b"x" * (adapter.MAX_RESPONSE + 1)))
        if scenario == "compressed":
            return httpx.Response(200, headers={"Content-Encoding": "br"}, stream=httpx.ByteStream(b"x"))
        result = {"ApplicationID": APP, "Command": "PANToken", "Mode": "Test",
                  "ExpiryDate": "122029", "PAN": adapter._TEST_MASK, "TransactionIndex": TOKEN,
                  "RequestID": REQ, "Result": {"Status": "0", "Code": "0"}}
        changes = {
            "wrong_application": {"ApplicationID": REQ}, "live": {"Mode": "Live"},
            "wrong_pan": {"PAN": "1111........1111"}, "wrong_expiry": {"ExpiryDate": "112029"},
            "zero_token": {"TransactionIndex": str(__import__("uuid").UUID(int=0))},
            "zero_request": {"RequestID": str(__import__("uuid").UUID(int=0))},
            "declined": {"Result": {"Status": "-1", "Code": "4"}},
        }
        result.update(changes.get(scenario, {}))
        return httpx.Response(200, stream=httpx.ByteStream(json.dumps({"Version": "2.0", "Direction": "Response", "Enquiry": result}).encode("utf-8")))
    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
        evidence = adapter._exchange(client, CONFIG, expiry=EXPIRY, today=TODAY)
    assert len(seen) == 1
    assert evidence.outcome == expected
    assert not any((evidence.provider_certified, evidence.payment_authorized, evidence.posting_enabled, evidence.live_enabled))
    assert TOKEN not in repr(evidence) and REQ not in repr(evidence) and adapter._TEST_PAN not in repr(evidence)
    if scenario == "success":
        debit = build_tokenized_cit(CONFIG, evidence.token, amount=Decimal("20"),
                                    currency="LSL", reference="fixture-debit", trace="fixture-trace")
        assert debit["Transaction"]["PANFormat"] == "TransactionIndex"
        assert debit["Transaction"]["ExpiryDate"] == EXPIRY
        assert debit["Transaction"]["PAN"] == adapter._TEST_MASK
        assert debit["Transaction"]["Mode"] == "Test"
    else:
        assert evidence.token is None and evidence.request_id is None


@pytest.mark.parametrize("expiry", ["1126", "0029", "1329", "122029", "1299", None])
def test_invalid_expiry(expiry):
    with pytest.raises(ValueError):
        adapter._body(CONFIG, expiry=expiry, today=TODAY)


@pytest.mark.parametrize("switch,test,legacy,approved", [
    (False, True, True, True), (True, False, True, True),
    (True, True, False, True), (True, True, True, False),
])
def test_network_gate(monkeypatch, switch, test, legacy, approved):
    monkeypatch.setattr(adapter.settings, "IVERI_SANDBOX_TOKENIZATION_ENABLED", switch)
    monkeypatch.setattr(adapter, "_client", lambda: pytest.fail("Network must not be opened"))
    with pytest.raises(ValueError):
        adapter.tokenize_approved_test_fixture(CONFIG, expiry=EXPIRY,
            operator_confirmed_test=test, legacy_confirmed=legacy,
            acquirer_confirmed_test_instrument=approved)


def test_explicit_opt_in_uses_exact_transport(monkeypatch):
    monkeypatch.setattr(adapter.settings, "IVERI_SANDBOX_TOKENIZATION_ENABLED", True)
    seen = []
    def handler(request):
        seen.append(request)
        assert json.loads(request.content)["Enquiry"]["Mode"] == "Test"
        return httpx.Response(403)
    monkeypatch.setattr(adapter, "_client", lambda: httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False))
    today = date.today()
    expiry = today.strftime("%m%y")
    evidence = adapter.tokenize_approved_test_fixture(CONFIG, expiry=expiry,
        operator_confirmed_test=True, legacy_confirmed=True, acquirer_confirmed_test_instrument=True)
    assert evidence.outcome == "http_review_required" and len(seen) == 1
