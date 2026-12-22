from decimal import Decimal
from copy import deepcopy
import base64

import pytest

from providers.iveri.cards import CardToken
from providers.iveri.config import IVeriTestConfig
from providers.iveri.three_ds import build_enrollment, inspect_untrusted_result

CERT = "11111111-1111-4111-8111-111111111111"
APP = "22222222-2222-4222-8222-222222222222"
TOKEN = "33333333-3333-4333-8333-333333333333"
URL = "https://merchant.example/3ds/result"


def enrollment(url=URL):
    return build_enrollment(IVeriTestConfig(CERT, APP),
                            CardToken(TOKEN, "4242........4242", "1229"),
                            amount=Decimal("2000"), currency="LSL",
                            reference="order-3ds", return_url=url,
                            approved_return_url=URL)


def result_fixture():
    return {**enrollment().fields, "ResultCode": "0",
            "ElectronicCommerceIndicator": "ThreeDSecure",
            "CardHolderAuthenticationData": base64.b64encode(b"x" * 20).decode(),
            "ThreeDSecure_ProtocolVersion": "2.3.1",
            "ThreeDSecure_DSTransID": TOKEN,
            "JWT": "unverified-placeholder"}


def test_enrollment_contract():
    request = enrollment()
    assert request.endpoint == "https://portal.nedsecure.co.za/threedsecure/EnrollmentInitial"
    assert request.fields["Amount"] == "200000"
    assert request.fields["PANFormat"] == "TransactionIndex"
    assert request.fields["ReturnUrl"] == URL
    assert "CertificateID" not in request.fields
    assert "CardSecurityCode" not in request.fields
    assert TOKEN not in repr(request)


@pytest.mark.parametrize("url", ["http://merchant.example/3ds/result",
                                "https://attacker.example/result", URL + "#fragment"])
def test_return_url_is_exact(url):
    with pytest.raises(ValueError):
        enrollment(url)


def test_matching_browser_result_is_never_verified():
    evidence = inspect_untrusted_result(enrollment(), result_fixture())
    assert evidence.outcome == "unverified_shape"
    assert evidence.debit_fields["ElectronicCommerceIndicator"] == "ThreeDSecure"
    assert "JWT" not in evidence.debit_fields
    assert evidence.debit_fields["CardHolderAuthenticationData"] not in repr(evidence)


@pytest.mark.parametrize("key,value,outcome", [
    ("Amount", "1", "mismatch"), ("Currency", "ZAR", "mismatch"),
    ("ApplicationID", CERT, "mismatch"), ("MerchantReference", "other", "mismatch"),
    ("ResultCode", "1", "not_fully_authenticated"),
    ("ElectronicCommerceIndicator", "ThreeDSecureAttempted", "not_fully_authenticated"),
    ("CardHolderAuthenticationData", "invalid", "invalid"),
    ("ThreeDSecure_DSTransID", "invalid", "invalid"),
])
def test_reject_invalid_evidence(key, value, outcome):
    data = deepcopy(result_fixture())
    data[key] = value
    evidence = inspect_untrusted_result(enrollment(), data)
    assert evidence.outcome == outcome
    assert not evidence.debit_fields


@pytest.fixture(scope="module")
def signer():
    from cryptography.hazmat.primitives.asymmetric import rsa
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def signed(signer):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from cryptography.hazmat.primitives import serialization
    import jwt
    now = datetime.now(timezone.utc)
    public = signer.public_key().public_bytes(serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    settings = SimpleNamespace(IVERI_SANDBOX_JWT_ISSUER="test-issuer",
        IVERI_SANDBOX_JWT_AUDIENCE="test-audience", IVERI_SANDBOX_JWT_PUBLIC_KEY=public,
        IVERI_SANDBOX_JWT_CONTRACT_CONFIRMED=True)
    fields = result_fixture()
    for name in ("JWT", "PAN", "TransactionIndex", "PANFormat", "ExpiryDate", "ReturnUrl"):
        fields.pop(name, None)
    fields["ThreeDSecure_TransactionStatus"] = "Y"

    def issue(**changes):
        claims = dict(fields, iss="test-issuer", aud="test-audience",
                      iat=int(now.timestamp()), exp=int(now.timestamp())+120)
        claims.update(changes)
        return jwt.encode(claims, signer, algorithm="RS256")

    fields["JWT"] = issue()
    return settings, fields, now, issue


def test_verified_return_cannot_debit(signed):
    from providers.iveri.callback_verification import verify
    settings, fields, now, issue = signed
    assert verify(enrollment(), fields, settings, now) == {
        "outcome":"sandbox_authenticated", "signature_verified":True,
        "authentication_verified":True, "debit_authorized":False}
    fields["ThreeDSecure_TransactionStatus"] = "N"
    fields.pop("JWT")
    fields["JWT"] = issue()
    result = verify(enrollment(), fields, settings, now)
    assert not result["authentication_verified"] and not result["debit_authorized"]


@pytest.mark.parametrize("changes", [
    {"iss":"other"}, {"aud":"other"}, {"iat":1}, {"exp":1}, {"Amount":"1"},
    {"ApplicationID":CERT}, {"MerchantReference":"wrong"}, {"Currency":"ZAR"},
    {"ResultCode":"1"}, {"ThreeDSecure_PAResStatus":"N"},
    {"CardHolderAuthenticationData":None}, {"ThreeDSecure_DSTransID":CERT}])
def test_signed_claims_must_match(signed, changes):
    from providers.iveri.callback_verification import verify
    settings, fields, now, issue = signed
    fields.pop("JWT")
    fields["JWT"] = issue(**changes)
    with pytest.raises(ValueError):
        verify(enrollment(), fields, settings, now)


def test_untrusted_callback_never_passes(signed):
    from providers.iveri.callback_verification import verify
    settings, fields, now, _ = signed
    for token in ("", "invalid", fields["JWT"][:-12]+"AAAAAAAAAAAA"):
        with pytest.raises(ValueError):
            verify(enrollment(), dict(fields, JWT=token), settings, now)
    settings.IVERI_SANDBOX_JWT_CONTRACT_CONFIRMED = False
    with pytest.raises(ValueError):
        verify(enrollment(), fields, settings, now)


def test_callback_replay_and_expiry(signed):
    from datetime import timedelta
    from types import SimpleNamespace
    from providers.iveri.callback_verification import issued_at
    _, _, now, _ = signed
    audit = SimpleNamespace(created_at=now, metadata_json=dict(
        outcome="issued", environment="sandbox", mpi="bankserv"))
    assert issued_at(audit, now, "bankserv") == now
    with pytest.raises(ValueError):
        issued_at(audit, now+timedelta(minutes=10), "bankserv")
    audit.metadata_json["outcome"] = "sandbox_authenticated"
    with pytest.raises(ValueError):
        issued_at(audit, now, "bankserv")
