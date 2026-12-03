import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from database.schemas.checkout import PublicCheckoutPay
from database.schemas.gateway import GatewayProviderConfigUpsert
from database.schemas.payments import PaymentIntentCreate, PayoutCreate, TransferCreate
from integrations.registry import PROVIDER_BUILDERS, get_provider


@pytest.mark.parametrize("provider", ["ecocash", "fnb", "paypal", "golink", "unknown"])
def test_retired_providers_rejected(provider):
    assert set(PROVIDER_BUILDERS) == {"mpesa"}
    with pytest.raises(HTTPException):
        get_provider(provider)
    with pytest.raises(ValidationError, match="Only M-PESA"):
        PublicCheckoutPay(provider=provider, phone="+26659123456")
    for model, extra in [
        (PaymentIntentCreate, {"customer": {"phone": "+26659123456"}}),
        (PayoutCreate, {"destination_phone": "+26659123456"}),
        (TransferCreate, {"receiver_party_code": "123456"}),
    ]:
        with pytest.raises(ValidationError, match="Only M-PESA"):
            model(provider=provider, amount="20", reference="test", **extra)


def test_mpesa_checkout_normalization():
    request = PublicCheckoutPay(provider=" MPESA ", phone="+26659123456")
    assert request.provider == "mpesa"


@pytest.mark.parametrize("provider", ["ecocash", "fnb", "paypal", "golink", "unknown"])
def test_gateway_configuration_rejects_retired_providers(provider):
    with pytest.raises(ValidationError):
        GatewayProviderConfigUpsert(provider=provider)


def test_gateway_configuration_defaults_to_mpesa():
    assert GatewayProviderConfigUpsert().provider == "mpesa"


def test_gateway_write_schema_excludes_retired_credentials():
    retired = {"password", "client_secret", "merchant_pin", "client_id", "webhook_id",
               "username", "card_enabled", "vault_enabled", "terminal_id"}
    assert retired.isdisjoint(GatewayProviderConfigUpsert.model_fields)
    payload = GatewayProviderConfigUpsert(password="obsolete", client_secret="obsolete")
    assert payload.api_key is None
    assert retired.isdisjoint(payload.model_dump())
