"""Allowlisted structural projection of JSON gateway messages; never raw storage."""
import re
from uuid import UUID

_ENUMS = {"Version": {"2.0"}, "Direction": {"Request", "Response"},
          "ProductType": {"Enterprise"}, "ProductVersion": {"WebAPI"},
          "Command": {"PANToken", "Debit", "TransactionStatus"},
          "Mode": {"Test", "test"}, "Currency": {"LSL"}}
_CONTAINERS = {"Result", "Enquiry", "Transaction", "TransactionStatus"}
_IDS = {"RequestID", "ApplicationID", "CertificateID"}

_SIGNALS = ("certificate", "application", "authentication", "permission", "expiry",
            "invalid", "test", "general error", "exception", "currency", "amount",
            "merchanttrace", "merchantreference", "not allowed", "not enabled",
            "not supported", "terminal", "3d secure", "required", "duplicate")


def debit_diagnostics(tx, *, trace, amount, currency):
    """Only fixed labels and result signals. Never copy uncorrelated identifiers."""
    if not isinstance(tx, dict):
        return {}
    expected = {"MerchantTrace": trace, "Amount": amount, "Currency": currency}
    differences = {name: "missing" if tx.get(name) in (None, "") else "different"
                   for name, value in expected.items() if tx.get(name) != value}
    diagnostic = {"field_mismatches": differences}
    result = tx.get("Result")
    if isinstance(result, dict):
        for key in ("Code", "Status"):
            value = result.get(key)
            if isinstance(value, str) and re.fullmatch(r"-?[0-9]{1,3}", value):
                diagnostic[key] = value
        description = result.get("Description")
        if isinstance(description, str):
            diagnostic["DescriptionSignals"] = _signals(description)
    return diagnostic


def _signals(description):
    normalized = " ".join(description.lower().split())
    return [word for word in _SIGNALS if word in normalized]


def project_gateway_result(payload):
    def project(node, depth=0):
        if not isinstance(node, dict) or depth > 5:
            return {}
        out = {}
        for key, value in node.items():
            if key in _CONTAINERS and isinstance(value, dict):
                out[key] = project(value, depth+1)
            elif key in _ENUMS and isinstance(value, str) and value in _ENUMS[key]:
                out[key] = value
            elif key in _IDS and isinstance(value, str) and len(value) <= 38:
                try:
                    out[key] = str(UUID(value))
                except ValueError:
                    pass
            elif key in {"Code", "Status", "Amount"} and isinstance(value, str) and re.fullmatch(r"-?[0-9]{1,9}", value):
                out[key] = value
            elif key == "Description" and isinstance(value, str):
                out["DescriptionSignals"] = _signals(value)
            elif key in {"PAN", "CVV", "ExpiryDate", "TransactionIndex", "Password", "Digest", "Token"}:
                out[key] = "[REDACTED]"
        return out
    return project(payload) if isinstance(payload, dict) else {"format": "unrecognized"}
