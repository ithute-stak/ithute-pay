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


@pytest.mark.parametrize("payload,expected,code", [
    ({"Result": {"Status": "-1", "Code": "255", "Description": "private-sentinel"}},
     "uncorrelated_gateway_error", "255"),
    ({"Result": {"Status": "0", "Code": "0", "TransactionIndex": TOKEN}},
     "response_review_required", None),
    ({"Result": {"Status": "-1", "Code": "0000"}}, "response_review_required", None),
    ({"Result": {"Status": "-1", "Code": 255}}, "response_review_required", None),
    ({"Result": {"Status": "-1", "Code": "12345"}}, "response_review_required", None),
    ({"Result": {"Status": "-1", "Code": "private-sentinel"}}, "response_review_required", None),
    ({"Result": {"Status": "-1", "Code": "255"}, "Enquiry": {}},
     "response_review_required", None),
    ({"Result": {"Status": "-1", "Code": "255"}, "Transaction": {}},
     "response_review_required", None),
])
def test_uncorrelated_gateway_failure_is_diagnostic_only(payload, expected, code):
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(200, stream=httpx.ByteStream(json.dumps(payload).encode()))
    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
        result = adapter._exchange(client, CONFIG, expiry=EXPIRY, today=TODAY)
    assert len(calls) == 1 and result.outcome == expected and result.provider_code == code
    assert result.token is None and result.request_id is None and result.config_binding is None
    assert not any((result.provider_certified, result.payment_authorized, result.posting_enabled, result.live_enabled))
    assert "private-sentinel" not in repr(result) and TOKEN not in repr(result)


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


from providers.iveri import sandbox_debit_test as debit_adapter

DEBIT_REF="cert-debit-"+"1"*32
DEBIT_TRACE="cert-trace-"+"2"*32
DEBIT_TERMS=dict(expiry=EXPIRY,today=TODAY,reference=DEBIT_REF,trace=DEBIT_TRACE)


@pytest.mark.parametrize("scenario,expected",[
    ("approved","reported_test_approval"),("denied","review_required"),
    ("wrong_ref","response_review_required"),("wrong_trace","response_review_required"),
    ("wrong_app","response_review_required"),("wrong_amount","response_review_required"),
    ("wrong_currency","response_review_required"),("live","response_review_required"),
    ("zero_id","response_review_required"),("duplicate","response_review_required"),
    ("oversize","response_review_required"),("redirect","http_review_required"),
    ("timeout","transport_unavailable"),("compressed","response_review_required"),
])
def test_fixed_debit_certification_transport(scenario,expected):
    seen=[]
    def handler(request):
        seen.append(request)
        assert request.method=="POST"
        assert str(request.url)=="https://portal.nedsecure.co.za/api/transactions"
        body=json.loads(request.content)
        tx=body["Transaction"]
        assert body["Direction"]=="Request" and body["ProductVersion"]=="WebAPI"
        assert tx=={"ApplicationID":"{"+APP.upper()+"}","Command":"Debit","Mode":"Test",
            "Amount":"100","Currency":"LSL","ExpiryDate":EXPIRY,"PAN":adapter._TEST_PAN,
            "MerchantReference":DEBIT_REF,"MerchantTrace":DEBIT_TRACE}
        if scenario=="timeout":
            raise httpx.ReadTimeout("redacted")
        if scenario=="redirect":
            return httpx.Response(302,headers={"Location":"https://example.invalid"})
        if scenario=="duplicate":
            return httpx.Response(200,stream=httpx.ByteStream(b'{"Version":"2.0","Version":"2.0"}'))
        if scenario=="oversize":
            return httpx.Response(200,stream=httpx.ByteStream(b"x"*(debit_adapter.MAX_RESPONSE+1)))
        if scenario=="compressed":
            return httpx.Response(200,headers={"Content-Encoding":"br"},stream=httpx.ByteStream(b"x"))
        received={k:v for k,v in tx.items() if k not in ("PAN","ExpiryDate")}
        received.update(RequestID=REQ,TransactionIndex=TOKEN,Result={"Status":"0","Code":"0"})
        received.update({
            "denied":{"Result":{"Status":"-1","Code":"4"}},
            "wrong_ref":{"MerchantReference":"other"},"wrong_trace":{"MerchantTrace":"other"},
            "wrong_app":{"ApplicationID":REQ},"wrong_amount":{"Amount":"101"},
            "wrong_currency":{"Currency":"ZAR"},"live":{"Mode":"Live"},
            "zero_id":{"RequestID":"00000000-0000-0000-0000-000000000000"},
        }.get(scenario,{}))
        return httpx.Response(200,stream=httpx.ByteStream(json.dumps({
            "Version":"2.0","Direction":"Response","Transaction":received}).encode()))
    with httpx.Client(transport=httpx.MockTransport(handler),follow_redirects=False) as client:
        result=debit_adapter._exchange(client,CONFIG,**DEBIT_TERMS)
    assert len(seen)==1 and result.outcome==expected
    assert not any((result.payment_verified,result.provider_certified,result.retry_authorized,
        result.posting_enabled,result.live_enabled))
    assert TOKEN not in repr(result) and REQ not in repr(result)


@pytest.mark.parametrize("missing",["switch","confirm_test_application","confirm_legacy_authentication",
    "confirm_test_instrument","confirm_lsl_test_debit"])
def test_fixed_debit_requires_all_explicit_gates(monkeypatch,missing):
    monkeypatch.setattr(debit_adapter.settings,"IVERI_SANDBOX_DEBIT_TEST_ENABLED",missing!="switch")
    monkeypatch.setattr(debit_adapter,"_client",lambda:pytest.fail("Network must not open"))
    confirmations={k:k!=missing for k in ("confirm_test_application","confirm_legacy_authentication",
        "confirm_test_instrument","confirm_lsl_test_debit")}
    with pytest.raises(ValueError):
        debit_adapter.execute_confirmed_test(CONFIG,**DEBIT_TERMS,**confirmations)


def test_fixed_debit_opaque_identity_and_expiry():
    for invalid in ({"expiry":"1126"},{"reference":"arbitrary"},{"trace":"arbitrary"}):
        with pytest.raises(ValueError):
            debit_adapter.prepare(CONFIG,**{**DEBIT_TERMS,**invalid})


from providers.iveri import certification_status as status_adapter
import hashlib
from uuid import UUID


@pytest.mark.parametrize("scenario,expected",[
    ("approved","reported_test_approval"),("denied","review_required"),
    ("wrong_ref","correlation_mismatch"),("wrong_trace","correlation_mismatch"),
    ("wrong_app","correlation_mismatch"),("wrong_amount","correlation_mismatch"),
    ("wrong_currency","correlation_mismatch"),("wrong_request","correlation_mismatch"),
    ("live","correlation_mismatch"),("wrong_command","correlation_mismatch"),
    ("duplicate","response_review_required"),("oversize","response_review_required"),
    ("redirect","http_review_required"),("timeout","transport_unavailable"),
])
def test_certification_status_correlates_original_debit(scenario,expected):
    seen=[]
    def handler(request):
        seen.append(request)
        body=json.loads(request.content)
        assert "Transaction" not in body
        assert body["Enquiry"]=={"ApplicationID":"{"+APP.upper()+"}","Command":"TransactionStatus",
            "Mode":"Test","OriginalMerchantReference":DEBIT_REF}
        if scenario=="timeout":
            raise httpx.ReadTimeout("redacted")
        if scenario=="redirect":
            return httpx.Response(302,headers={"Location":"https://example.invalid"})
        if scenario=="duplicate":
            return httpx.Response(200,stream=httpx.ByteStream(b'{"Version":"2.0","Version":"2.0"}'))
        if scenario=="oversize":
            return httpx.Response(200,stream=httpx.ByteStream(b"x"*(status_adapter.MAX_RESPONSE+1)))
        tx={"ApplicationID":APP,"Mode":"Test","Command":"Debit","MerchantReference":DEBIT_REF,
            "MerchantTrace":DEBIT_TRACE,"Amount":"100","Currency":"LSL","RequestID":REQ,
            "Result":{"Status":"0","Code":"0"}}
        tx.update({"denied":{"Result":{"Status":"-1","Code":"4"}},
            "wrong_ref":{"MerchantReference":"other"},"wrong_trace":{"MerchantTrace":"other"},
            "wrong_app":{"ApplicationID":TOKEN},"wrong_amount":{"Amount":"101"},
            "wrong_currency":{"Currency":"ZAR"},"wrong_request":{"RequestID":TOKEN},
            "live":{"Mode":"Live"},"wrong_command":{"Command":"Credit"}}.get(scenario,{}))
        enquiry={**body["Enquiry"],"TransactionStatus":tx}
        return httpx.Response(200,stream=httpx.ByteStream(json.dumps({
            "Version":"2.0","Direction":"Response","Enquiry":enquiry}).encode()))
    with httpx.Client(transport=httpx.MockTransport(handler),follow_redirects=False) as client:
        evidence=status_adapter._exchange(client,CONFIG,reference=DEBIT_REF,trace=DEBIT_TRACE,
            expected_request_sha256=hashlib.sha256(str(UUID(REQ)).encode("ascii")).hexdigest())
    assert len(seen)==1 and evidence.outcome==expected
    assert not any((evidence.payment_verified,evidence.provider_certified,evidence.retry_authorized,evidence.posting_enabled))


@pytest.mark.parametrize("missing",["switch","confirm_test_application","confirm_legacy_authentication","confirm_readonly_only"])
def test_certification_status_requires_readonly_gate(monkeypatch,missing):
    monkeypatch.setattr(status_adapter.settings,"IVERI_SANDBOX_READONLY_ENABLED",missing!="switch")
    monkeypatch.setattr(status_adapter,"_client",lambda:pytest.fail("Network must not open"))
    with pytest.raises(ValueError):
        status_adapter.observe_confirmed_test(CONFIG,reference=DEBIT_REF,trace=DEBIT_TRACE,
            **{k:k!=missing for k in ("confirm_test_application","confirm_legacy_authentication","confirm_readonly_only")})
