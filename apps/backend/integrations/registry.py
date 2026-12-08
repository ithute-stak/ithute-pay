from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from database.config.config import settings
from database.models import Application, PlatformMerchantSettings, ProviderConfiguration, TenantProviderAccount
from integrations.simulator import SimulatorProvider
from providers.mpesa.factory import build_application_provider as build_mpesa_application_provider
from providers.mpesa.factory import build_default_provider as build_default_mpesa_provider
from providers.mpesa.factory import build_gateway_provider as build_mpesa_gateway_provider
from services.gateway_configuration import active_gateway_provider_configuration


PROVIDER_BUILDERS = {
    "mpesa": {
        "gateway": build_mpesa_gateway_provider,
        "application": build_mpesa_application_provider,
    },
}


def _provider_environment(application: Application) -> str:
    if application.environment == "test":
        return "sandbox"
    if application.environment == "live":
        return "production"
    raise HTTPException(status_code=409, detail="Unsupported application environment")


def _application_provider_config(
    db: Session,
    *,
    normalized: str,
    application_id: str | None,
) -> tuple[Application | None, ProviderConfiguration | None]:
    if not application_id:
        return None, None
    application = db.get(Application, application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Payment application not found")
    environment = _provider_environment(application)
    scope = select(ProviderConfiguration).where(
        ProviderConfiguration.merchant_id == application.merchant_id,
        ProviderConfiguration.provider == normalized,
    )
    # An application-specific disabled or mismatched profile must not silently
    # fall back to another account. Merchant-wide profiles are environment scoped.
    exact = db.scalars(scope.where(ProviderConfiguration.application_id == application_id)).all()
    rows = exact or db.scalars(scope.where(
        ProviderConfiguration.application_id.is_(None),
        ProviderConfiguration.environment == environment,
    )).all()
    if len(rows) > 1:
        raise HTTPException(status_code=409, detail="Ambiguous M-PESA merchant configuration")
    return application, rows[0] if rows else None


def _nonproduction_simulator():
    """Never substitute a simulated payment for a production payment."""
    if settings.is_production:
        raise HTTPException(status_code=503, detail="Live M-PESA provider is unavailable")
    return SimulatorProvider()


def _assert_shortcode(config, expected_shortcode: str | None) -> None:
    if expected_shortcode is not None and str(config.service_provider_code or "").strip() != expected_shortcode:
        raise HTTPException(status_code=409, detail="M-PESA shortcode does not match the merchant configuration")


def _is_master(db: Session, merchant_id: str) -> bool:
    master = db.scalar(select(PlatformMerchantSettings).where(
        PlatformMerchantSettings.active.is_(True),
        PlatformMerchantSettings.merchant_id == merchant_id,
        PlatformMerchantSettings.shared_custody_enabled.is_(False),
    ))
    return master is not None


def _independent_provider(db: Session, application: Application, config: ProviderConfiguration,
                          expected_shortcode: str | None):
    environment = _provider_environment(application)
    if not config.enabled or config.environment != environment:
        raise HTTPException(status_code=409, detail="M-PESA merchant configuration is disabled or environment mismatched")
    _assert_shortcode(config, expected_shortcode)
    if config.mode == "simulator" and environment == "sandbox":
        return SimulatorProvider()
    if config.mode != "live":
        raise HTTPException(status_code=409, detail="M-PESA merchant configuration is unavailable")
    # New independent company financial execution is not certified yet.
    if environment == "production":
        raise HTTPException(status_code=503, detail="Independent M-PESA production execution is not yet authorized")
    if not all((config.api_key_ciphertext, config.public_key, config.origin, config.service_provider_code)):
        raise HTTPException(status_code=409, detail="Independent M-PESA credentials are incomplete")
    owner = db.scalar(select(TenantProviderAccount).where(
        TenantProviderAccount.merchant_id == application.merchant_id,
        TenantProviderAccount.provider == "mpesa",
        TenantProviderAccount.environment == environment,
        TenantProviderAccount.shortcode == config.service_provider_code,
        TenantProviderAccount.ownership_status == "verified",
        TenantProviderAccount.enabled.is_(True),
    ))
    if owner is None:
        raise HTTPException(status_code=409, detail="Verified merchant M-PESA account required")
    return PROVIDER_BUILDERS["mpesa"]["application"](config, application_id=application.id)


def get_provider(name: str, *, db: Session | None = None, application_id: str | None = None,
                 expected_shortcode: str | None = None):
    """Select the authenticated merchant's own profile; never borrow master credentials.

    Only the explicitly bound master can use the gateway profile for an
    application. Unscoped internal administrative calls retain their gateway
    behavior. Missing independent credentials cannot trigger a real payment.
    """
    normalized = name.lower().strip()
    builders = PROVIDER_BUILDERS.get(normalized)
    if builders is None:
        raise HTTPException(status_code=400, detail=f"Provider '{name}' is not configured")
    if application_id and db is None:
        raise HTTPException(status_code=409, detail="Application-scoped routing requires a database")
    if expected_shortcode is not None and not application_id:
        raise HTTPException(status_code=409, detail="Shortcode routing requires an authenticated application")

    if db is not None and application_id:
        application, config = _application_provider_config(db, normalized=normalized, application_id=application_id)
        if config is not None:
            return _independent_provider(db, application, config, expected_shortcode)
        if not _is_master(db, application.merchant_id):
            if application.environment == "test" and expected_shortcode is None:
                return _nonproduction_simulator()
            raise HTTPException(status_code=409, detail="Independent M-PESA merchant configuration required")
        gateway_config = active_gateway_provider_configuration(db, normalized)
        if gateway_config is not None and gateway_config.environment == _provider_environment(application):
            _assert_shortcode(gateway_config, expected_shortcode)
            if gateway_config.mode == "simulator":
                if application.environment != "test":
                    raise HTTPException(status_code=503, detail="Live M-PESA provider is unavailable")
                return _nonproduction_simulator()
            if gateway_config.mode == "live":
                return builders["gateway"](gateway_config)
        if application.environment == "test" and expected_shortcode is None:
            return _nonproduction_simulator()
        raise HTTPException(status_code=409, detail="Master M-PESA configuration unavailable for application environment")

    if db is not None:
        gateway_config = active_gateway_provider_configuration(db, normalized)
        if gateway_config is not None:
            if gateway_config.mode == "simulator":
                return _nonproduction_simulator()
            return builders["gateway"](gateway_config)

    default_provider = build_default_mpesa_provider()
    return default_provider if default_provider is not None else _nonproduction_simulator()
