"""Scope-bound encrypted credentials; no legacy unbound ciphertext accepted."""
import hashlib
import json
from database.config.config import settings
from services.crypto_service import encrypt_local_secret, decrypt_local_secret
from .authentication import DigestCredentials
from .config import IVeriTestConfig


def require_key():
    key = settings.DATA_ENCRYPTION_KEY
    if not key or len(key) < 32 or key == settings.SECRET_KEY:
        raise ValueError("Dedicated encryption key required")


def seal_credentials(credentials: DigestCredentials, *, merchant_id: str, application_id: str) -> str:
    require_key()
    if not merchant_id or not application_id:
        raise ValueError("Credential scope required")
    return encrypt_local_secret(json.dumps({
        "schema": 1, "provider": "iveri", "environment": "sandbox",
        "merchant_id": merchant_id, "application_id": application_id,
        "certificate_id": credentials.config.certificate_id,
        "test_application_id": credentials.config.test_application_id,
        "digest_secret": credentials.secret}, separators=(",", ":")))


def open_credentials(ciphertext: str, *, merchant_id: str, application_id: str) -> DigestCredentials:
    require_key()
    try:
        data = json.loads(decrypt_local_secret(ciphertext))
        if (type(data["schema"]) is not int or data["schema"] != 1 or data["provider"] != "iveri"
                or data["environment"] != "sandbox" or data["merchant_id"] != merchant_id
                or data["application_id"] != application_id):
            raise ValueError("Scope mismatch")
        return DigestCredentials(IVeriTestConfig(data["certificate_id"], data["test_application_id"]), data["digest_secret"])
    except Exception:
        raise ValueError("Invalid scoped credentials; reprovision required") from None


def credential_revision(ciphertext: str) -> str:
    if not isinstance(ciphertext, str) or not ciphertext:
        raise ValueError("Credential revision unavailable")
    return hashlib.sha256(ciphertext.encode("ascii")).hexdigest()
