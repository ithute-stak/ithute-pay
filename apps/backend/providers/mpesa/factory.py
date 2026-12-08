from __future__ import annotations

from hashlib import sha256

from database.config.config import settings
from integrations.mpesa.client import MpesaClient, MpesaRuntimeConfig
from integrations.mpesa.contracts import CapabilityGuardedMpesaProvider
from integrations.mpesa.hardened import HardenedMpesaClient
from services.crypto_service import decrypt_local_secret
from services.gateway_configuration import decrypted_api_key


def _guard(client: MpesaClient, metadata: dict | None = None):
    return CapabilityGuardedMpesaProvider(client, (metadata or {}).get("capabilities"))


def _gateway_client(config):
    shortcode = str(config.service_provider_code or "").strip()
    namespace = f"gateway:{config.id}"
    return HardenedMpesaClient(MpesaRuntimeConfig(
        base_url=config.base_url,
        environment=config.environment,
        market=config.market,
        country=config.country,
        currency=config.currency,
        service_provider_code=shortcode,
        api_key=decrypted_api_key(config),
        public_key=config.public_key or "",
        origin=config.origin or settings.MPESA_ORIGIN,
        cache_namespace=namespace,
        session_activation_seconds=config.session_activation_seconds,
        timeout_seconds=config.request_timeout_seconds,
    ))


def build_gateway_provider(config):
    return _guard(_gateway_client(config), config.metadata_json or {})


def build_application_provider(config, *, application_id: str | None = None):
    api_key = decrypt_local_secret(config.api_key_ciphertext) if config.api_key_ciphertext else ""
    client = HardenedMpesaClient(MpesaRuntimeConfig(
        environment=config.environment,
        market=config.market,
        country=config.country,
        currency=config.currency,
        service_provider_code=config.service_provider_code or "",
        api_key=api_key,
        public_key=config.public_key or "",
        origin=config.origin or "",
        cache_namespace=f"merchant:{config.merchant_id}:application:{application_id}:profile:{config.id}:"
        + sha256(str(config.api_key_ciphertext or "").encode()).hexdigest(),
    ))
    return _guard(client, config.metadata_json or {})


def build_default_provider():
    if settings.MPESA_MODE == "simulator" or not settings.MPESA_ENABLED:
        return None
    return _guard(HardenedMpesaClient())
