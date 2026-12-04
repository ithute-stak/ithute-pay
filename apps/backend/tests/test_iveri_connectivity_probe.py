import json
import httpx
import pytest
from providers.iveri.config import IVeriTestConfig
from providers.iveri.connectivity_probe import _read_enquiry, legacy_test_enquiry, MAX_RESPONSE
from providers.iveri.contracts import NEDBANK_PORTAL, TRANSACTION_PATH

CONFIG=IVeriTestConfig("11111111-1111-4111-8111-111111111111",
    "22222222-2222-4222-8222-222222222222")
REFERENCE="test-reference"


def probe(change=None, raw=None, status=200):
    def handle(request):
        assert request.method=="POST"
        assert str(request.url)==NEDBANK_PORTAL+TRANSACTION_PATH
        assert "authenticationtoken" not in request.headers
        assert request.headers["accept-encoding"]=="identity"
        sent=json.loads(request.content)
        enquiry=sent["Enquiry"]
        assert enquiry["Mode"]=="Test" and enquiry["Command"]=="TransactionStatus"
        assert enquiry["OriginalMerchantReference"]==REFERENCE
        assert set(sent)=={"Version","CertificateID","ProductType","Direction","Enquiry"}
        payload={"Version":"2.0","Direction":"Response","Enquiry":{
            **enquiry,"TransactionStatus":{"MerchantReference":REFERENCE,
            "ApplicationID":CONFIG.test_application_id,"Result":{"Code":"0"}}}}
        if change:
            change(payload)
        return httpx.Response(status,stream=httpx.ByteStream(raw if raw is not None else json.dumps(payload).encode()))
    with httpx.Client(transport=httpx.MockTransport(handle),follow_redirects=False,trust_env=False) as client:
        return _read_enquiry(client,CONFIG,REFERENCE)


def test_correlated_response_not_payment_evidence():
    result=probe()
    assert result.outcome=="correlated_test_response"
    assert result.provider_code=="0"
    assert result.execution_authorized is False and result.posting_enabled is False
    assert REFERENCE not in repr(result)


@pytest.mark.parametrize("change",[
    lambda p:p["Enquiry"].update(Mode="Live"),
    lambda p:p["Enquiry"].update(OriginalMerchantReference="wrong"),
    lambda p:p["Enquiry"]["TransactionStatus"].update(ApplicationID="44444444-4444-4444-8444-444444444444"),
    lambda p:p["Enquiry"]["TransactionStatus"].update(Mode="Live"),
])
def test_mismatched_response(change):
    assert probe(change).outcome=="response_review_required"


def test_bounded_and_duplicate_response():
    assert probe(raw=b"x"*(MAX_RESPONSE+1)).outcome=="response_review_required"
    assert probe(raw=b'{"Version":"2.0","Version":"2.0"}').outcome=="response_review_required"
    assert probe(status=302).outcome=="http_review_required"
    assert probe(raw=b"["*2000+b"0"+b"]"*2000).outcome=="response_review_required"


def test_no_implicit_legacy_fallback():
    with pytest.raises(ValueError):
        legacy_test_enquiry(CONFIG,reference=REFERENCE,operator_confirmed_test=True,legacy_confirmed=False)


def test_tls_probe_is_fixed_head_without_credentials_or_redirects(monkeypatch):
    from providers.iveri import connectivity_probe
    requests=[]
    def handle(request):
        requests.append(request)
        assert request.method=="HEAD"
        assert str(request.url)==NEDBANK_PORTAL+TRANSACTION_PATH
        assert request.content==b""
        assert all(key not in request.headers for key in ("authorization","authenticationtoken","cookie"))
        return httpx.Response(302,headers={"Location":"https://external.invalid/"})
    monkeypatch.setattr(connectivity_probe,"_client",lambda:httpx.Client(
        transport=httpx.MockTransport(handle),follow_redirects=False,trust_env=False))
    result=connectivity_probe.tls_probe()
    assert result.outcome=="https_reachable" and result.http_status==302
    assert len(requests)==1
    assert result.execution_authorized is False and result.posting_enabled is False


def test_tls_probe_transport_failure_is_redacted(monkeypatch):
    from providers.iveri import connectivity_probe
    def handle(request):
        raise httpx.ConnectError("private diagnostic sentinel",request=request)
    monkeypatch.setattr(connectivity_probe,"_client",lambda:httpx.Client(
        transport=httpx.MockTransport(handle),follow_redirects=False,trust_env=False))
    result=connectivity_probe.tls_probe()
    assert result.outcome=="transport_unavailable" and result.http_status is None
    assert "private diagnostic sentinel" not in repr(result)
