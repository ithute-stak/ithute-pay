from dataclasses import replace
from decimal import Decimal
import pytest

from providers.iveri.config import IVeriTestConfig
from providers.iveri.cards import CardToken, build_tokenized_cit
from providers.iveri.payfac import SubmerchantFixture, attach_submerchant, FIELDS, COMMANDS

CERT = "11111111-1111-4111-8111-111111111111"
APP = "22222222-2222-4222-8222-222222222222"
CONFIG = IVeriTestConfig(CERT, APP)
PROFILE = SubmerchantFixture("merchant-1", APP, "sub-1", "Synthetic Store",
                            "Maseru", "Maseru", "100", "Synthetic address",
                            "5311", rehearsal_enabled=True)


def request():
    return build_tokenized_cit(CONFIG, CardToken("33333333-3333-4333-8333-333333333333",
        "4242........4242", "1229"), amount=Decimal("100"),
        currency="LSL", reference="order-1", trace="attempt-1")


@pytest.mark.parametrize("command", sorted(COMMANDS))
def test_required_fields(command):
    original = request()
    original["Transaction"]["Command"] = command
    result = attach_submerchant(CONFIG, PROFILE, merchant_id="merchant-1", request=original)
    assert all(result["Transaction"][key] for key in FIELDS)
    assert result["Transaction"]["MerchantSubID"] == "sub-1"
    assert not any(key in original["Transaction"] for key in FIELDS)


@pytest.mark.parametrize("changes", [{"suspended": True}, {"rehearsal_enabled": False},
                                      {"merchant_id": "other"}, {"application_id": CERT}])
def test_scope_and_status(changes):
    with pytest.raises(ValueError):
        attach_submerchant(CONFIG, replace(PROFILE, **changes), merchant_id="merchant-1", request=request())


@pytest.mark.parametrize("changes", [{"Mode": "Live"}, {"MerchantSubID": "spoof"},
                                    {"merchantsubid": "spoof"}, {"ApplicationID": CERT}])
def test_reject_override(changes):
    payload = request()
    payload["Transaction"].update(changes)
    with pytest.raises(ValueError):
        attach_submerchant(CONFIG, PROFILE, merchant_id="merchant-1", request=payload)


@pytest.mark.parametrize("level,key,value", [
    ("root", "certificateid", APP),
    ("root", "direction", "Response"),
    ("root", "producttype", "Other"),
    ("root", "transaction", {"Mode": "Live"}),
    ("root", "Enquiry", {}),
    ("root", "security", {}),
    ("root", "System", {}),
    ("transaction", "mode", "Live"),
    ("transaction", "applicationid", CERT),
    ("transaction", "command", "Credit"),
    ("transaction", "amount", "1"),
    ("transaction", "merchantreference", "other"),
    ("transaction", 1, "invalid key"),
])
def test_reject_ambiguous_wire_fields(level, key, value):
    payload = request()
    target = payload if level == "root" else payload["Transaction"]
    target[key] = value
    with pytest.raises(ValueError):
        attach_submerchant(CONFIG, PROFILE, merchant_id="merchant-1", request=payload)
    assert target[key] == value  # Rejection never rewrites caller data.


@pytest.mark.parametrize("level,key,value", [
    ("root", "Transaction", None),
    ("root", "Transaction", []),
    ("root", "CertificateID", None),
    ("transaction", "ApplicationID", "invalid"),
    ("transaction", "Command", []),
])
def test_malformed_contract_fails_closed(level, key, value):
    payload = request()
    target = payload if level == "root" else payload["Transaction"]
    target[key] = value
    with pytest.raises(ValueError):
        attach_submerchant(CONFIG, PROFILE, merchant_id="merchant-1", request=payload)


def test_incomplete_profile():
    with pytest.raises(ValueError):
        replace(PROFILE, postal_code="")
    with pytest.raises(ValueError):
        replace(PROFILE, category_code="0000")
