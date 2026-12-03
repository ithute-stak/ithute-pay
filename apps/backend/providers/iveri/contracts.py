"""Pure iVeri Enterprise REST contract primitives; no network or live dispatch."""
import hashlib
import hmac
from uuid import UUID

TRANSACTION_PATH = "/api/transactions"
NEDBANK_PORTAL = "https://portal.nedsecure.co.za"


def _identifier(value: str) -> str:
    return "{" + str(UUID(value)).upper() + "}"


def test_envelope(certificate_id: str, application_id: str, command: str,
                  fields: dict) -> dict:
    """Build an offline test envelope; caller cannot override identity or mode."""
    if command not in {"Debit", "Authorisation", "Credit", "Reversal", "Void"}:
        raise ValueError("Unsupported command")
    if set(fields) & {"ApplicationID", "Command", "Mode"}:
        raise ValueError("Reserved transaction field")
    # This foundation deliberately does not accept raw card data or arbitrary
    # transaction fields. Tokenized payment builders follow in a later phase.
    if fields:
        raise ValueError("Transaction-specific fields not enabled in phase one")
    return {"Version": "2.0", "CertificateID": _identifier(certificate_id),
            "ProductType": "Enterprise", "ProductVersion": "WebAPI",
            "Direction": "Request", "Transaction": {
                "ApplicationID": _identifier(application_id),
                "Command": command, "Mode": "Test"}}


def digest_token(secret: str, timestamp: str, resource: str,
                 query_string: str, data: bytes) -> str:
    """Documented HMAC primitive, not a complete authentication header."""
    if not secret or not timestamp.isascii() or not timestamp.isdecimal():
        raise ValueError("Secret and decimal Unix timestamp required")
    source = (timestamp + resource + query_string).encode("utf-8") + data
    return hmac.new(secret.encode("ascii"), source, hashlib.sha256).hexdigest()
