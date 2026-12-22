"""No gateway calls. Synthetic credentials and HTTP intercepts only."""
import base64
import json
from datetime import date
from urllib.parse import urlencode
from uuid import uuid4

import httpx
import pytest

from providers.iveri import sandbox_debit_test as debit, sandbox_enrollment as enrollment
from providers.iveri.cards import CardToken
from providers.iveri.config import IVeriTestConfig
from providers.iveri.tokenization import _TEST_MASK


@pytest.fixture
def config(monkeypatch):
    config = IVeriTestConfig(str(uuid4()), str(uuid4()))
    monkeypatch.setattr(debit.settings, "IVERI_SANDBOX_TEST_APPLICATION_ID", config.test_application_id)
    return config


def form(config, mpi="bankserv", scenario="challenge"):
    return enrollment.start(config, mpi=mpi, scenario=scenario, audit_id=str(uuid4()), today=date(2026, 12, 22))


@pytest.mark.parametrize("mpi", ["bankserv", "cybersource"])
@pytest.mark.parametrize("scenario", ["frictionless", "challenge", "failure"])
def test_enrollment(config, mpi, scenario):
    f = form(config, mpi, scenario)
    assert f.endpoint == "https://portal.nedsecure.co.za/threedsecure/EnrollmentInitial"
    assert f.fields["ReturnUrl"] == "https://api.pay.ithute.co.ls/iveri-test/3ds-return"
    assert f.fields["Amount"] == "100" and f.fields["ExpiryDate"] == "012029"
    assert f.fields["PAN"] not in repr(f)
    assert "CertificateID" not in f.fields


def test_browser_claim_never_verifies_or_authorizes(config):
    f = form(config)
    payload = dict(f.fields, JWT="not-a-signature", ResultCode="0",
                   ElectronicCommerceIndicator="ThreeDSecure",
                   CardHolderAuthenticationData=base64.b64encode(bytes(20)).decode(),
                   ThreeDSecure_ProtocolVersion="2.2.0", ThreeDSecure_DSTransID=str(uuid4()))
    data = urlencode(payload).encode()
    _, parsed = enrollment.parse_return(data)
    assert enrollment.observe(f, parsed) == dict(outcome="unverified_shape", jwt_present=True,
        authentication_verified=False, debit_authorized=False)
    with pytest.raises(ValueError):
        enrollment.parse_return(data + b"&amount=100")
    with pytest.raises(ValueError):
        enrollment.observe(f, dict(payload, Currency="ZAR"))


def terms():
    return dict(today=date(2026, 12, 22), reference="cert-debit-" + uuid4().hex,
                trace="cert-trace-" + uuid4().hex)


def test_profile_pin_and_fixture(config, monkeypatch):
    with pytest.raises(ValueError):
        debit.prepare_token_debit(config, CardToken(str(uuid4()), "1234........2345", "0929"), **terms())
    monkeypatch.setattr(debit.settings, "IVERI_SANDBOX_TEST_APPLICATION_ID", str(uuid4()))
    with pytest.raises(ValueError):
        form(config)
    with pytest.raises(ValueError):
        debit.prepare_token_debit(config, CardToken(str(uuid4()), _TEST_MASK, "0929"), **terms())


def test_token_dispatch(config, monkeypatch):
    token = CardToken(str(uuid4()), _TEST_MASK, "0929")
    seen = []

    def respond(request):
        seen.append(request)
        tx = json.loads(request.content)["Transaction"]
        assert str(request.url) == config.portal + "/api/transactions"
        assert tx["PAN"] == _TEST_MASK and tx["PANFormat"] == "TransactionIndex"
        assert tx["Amount"] == "100" and tx["Currency"] == "LSL" and tx["Mode"] == "Test"
        tx.update(Result=dict(Code="255", Status="-1", Description="General error"))
        body = json.dumps(dict(Version="2.0", Direction="Response", Transaction=tx)).encode()
        return httpx.Response(200, stream=httpx.ByteStream(body))

    monkeypatch.setattr(debit, "_client", lambda: httpx.Client(transport=httpx.MockTransport(respond)))
    for key in ["IVERI_SANDBOX_DEBIT_TEST_ENABLED", "IVERI_SANDBOX_TOKENIZATION_ENABLED",
                "IVERI_SANDBOX_TOKEN_DEBIT_ENABLED"]:
        monkeypatch.setattr(debit.settings, key, True)
    with pytest.raises(ValueError):
        debit.execute_token_debit(config, token, confirmed=False, **terms())
    assert not seen
    result = debit.execute_token_debit(config, token, confirmed=True, **terms())
    assert len(seen) == 1
    assert result.outcome == "review_required" and not result.payment_verified
    assert token.transaction_index.lower() not in json.dumps(result.gateway_evidence).lower()
    assert not result.retry_authorized
