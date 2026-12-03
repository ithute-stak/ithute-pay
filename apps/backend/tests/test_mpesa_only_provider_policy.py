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


def test_production_registry_never_implicitly_simulates(monkeypatch):
    from integrations import registry
    monkeypatch.setattr(registry.settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(registry, "build_default_mpesa_provider", lambda: None)
    with pytest.raises(HTTPException) as exc:
        registry.get_provider("mpesa")
    assert exc.value.status_code == 503


def test_development_registry_preserves_simulator(monkeypatch):
    from integrations import registry
    monkeypatch.setattr(registry.settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(registry, "build_default_mpesa_provider", lambda: None)
    assert isinstance(registry.get_provider("mpesa"), registry.SimulatorProvider)


def test_production_shortcode_rejects_simulator(monkeypatch):
    from types import SimpleNamespace
    from services import tenant_routing
    monkeypatch.setattr(tenant_routing.settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(
        tenant_routing, "active_gateway_provider_configuration",
        lambda *args: SimpleNamespace(enabled=True, mode="simulator"),
    )
    resource = SimpleNamespace(provider="mpesa", metadata_json={"business_shortcode": "123456"})
    with pytest.raises(HTTPException) as exc:
        tenant_routing.provider_for_resource(object(), resource)
    assert exc.value.status_code == 503


def test_explicit_test_application_can_simulate(monkeypatch):
    from types import SimpleNamespace
    from integrations import registry
    monkeypatch.setattr(registry.settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(
        registry, "_application_provider_config",
        lambda *args, **kwargs: (
            SimpleNamespace(environment="test"), SimpleNamespace(mode="simulator"),
        ),
    )
    assert isinstance(
        registry.get_provider("mpesa", db=object(), application_id="test-app"),
        registry.SimulatorProvider,
    )


def test_production_catalogue_excludes_simulator_fallback(monkeypatch):
    from services import payment_methods
    monkeypatch.setattr(payment_methods.settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(payment_methods.settings, "MPESA_MODE", "simulator")
    monkeypatch.setattr(payment_methods.settings, "MPESA_CURRENCY", "LSL")
    monkeypatch.setattr(payment_methods, "_active_rows", lambda db: [])
    assert payment_methods.payment_method_catalog(object(), "LSL")["methods"] == []


def test_development_catalogue_preserves_simulator(monkeypatch):
    from services import payment_methods
    monkeypatch.setattr(payment_methods.settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(payment_methods.settings, "MPESA_MODE", "simulator")
    monkeypatch.setattr(payment_methods.settings, "MPESA_CURRENCY", "LSL")
    monkeypatch.setattr(payment_methods, "_active_rows", lambda db: [])
    methods = payment_methods.payment_method_catalog(object(), "LSL")["methods"]
    assert len(methods) == 1
    assert methods[0]["provider"] == "mpesa"
    assert methods[0]["environment"] == "sandbox"


def test_production_catalogue_filters_simulator_rows(monkeypatch):
    from services import payment_methods
    monkeypatch.setattr(payment_methods.settings, "ENVIRONMENT", "production")

    class EmptyResult:
        def all(self):
            return []

    class RecordingSession:
        def scalars(self, query):
            from sqlalchemy.dialects import postgresql
            sql = str(query.compile(
                dialect=postgresql.dialect(),
                compile_kwargs={"literal_binds": True},
            ))
            assert "gateway_provider_configurations.mode = 'live'" in sql
            return EmptyResult()

    assert payment_methods._active_rows(RecordingSession()) == []


def test_production_gateway_cannot_activate_simulator():
    from types import SimpleNamespace
    from services.gateway_configuration import validate_configuration_for_activation
    row = SimpleNamespace(enabled=True, provider="mpesa", environment="production", mode="simulator")
    with pytest.raises(HTTPException) as exc:
        validate_configuration_for_activation(row)
    assert exc.value.status_code == 409


def test_sandbox_gateway_can_activate_simulator():
    from types import SimpleNamespace
    from services.gateway_configuration import validate_configuration_for_activation
    row = SimpleNamespace(enabled=True, provider="mpesa", environment="sandbox", mode="simulator")
    validate_configuration_for_activation(row)
