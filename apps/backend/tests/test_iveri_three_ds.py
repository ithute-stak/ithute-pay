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
