"""Offline 3DS form and evidence contracts. Never trust unsigned browser data."""
from dataclasses import dataclass, field
from decimal import Decimal
import base64
import re
from urllib.parse import urlsplit
from uuid import UUID

from .cards import CardToken, build_tokenized_cit
from .config import IVeriTestConfig

ENROLLMENT_PATH = "/threedsecure/EnrollmentInitial"


@dataclass(frozen=True)
class Enrollment:
    endpoint: str
    fields: dict[str, str] = field(repr=False)


def build_enrollment(config: IVeriTestConfig, token: CardToken, *,
                     amount: Decimal, currency: str, reference: str,
                     return_url: str, approved_return_url: str) -> Enrollment:
    """Build a fixture with an exact, server-configured callback URL."""
    parsed = urlsplit(return_url)
    if (return_url != approved_return_url or parsed.scheme != "https"
            or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.fragment):
        raise ValueError("Unapproved return URL")
    transaction = build_tokenized_cit(config, token, amount=amount, currency=currency,
                                      reference=reference, trace=reference)["Transaction"]
    fields = {key: transaction[key] for key in (
        "ApplicationID", "MerchantReference", "Amount", "Currency",
        "PAN", "ExpiryDate", "PANFormat", "TransactionIndex")}
    fields["ReturnUrl"] = return_url
    return Enrollment(config.portal + ENROLLMENT_PATH, fields)


@dataclass(frozen=True)
class AuthenticationShape:
    outcome: str
    debit_fields: dict[str, str] = field(default_factory=dict, repr=False)


def _valid_auth_data(value: str) -> bool:
    return isinstance(value, str) and len(value) == 28 and len(base64.b64decode(value, validate=True)) == 20


def inspect_untrusted_result(enrollment: Enrollment, result: dict) -> AuthenticationShape:
    """Validate shape only. Even matching data cannot establish authenticity.

    Only fully authenticated fixtures are mapped. Attempted authentication is
    deliberately not accepted. No JWT verification, callback or dispatch exists.
    """
    try:
        expected = enrollment.fields
        if UUID(result["ApplicationID"]) != UUID(expected["ApplicationID"]):
            return AuthenticationShape("mismatch")
        if any(result[key] != expected[key] for key in ("MerchantReference", "Amount", "Currency")):
            return AuthenticationShape("mismatch")
        if result["ResultCode"] != "0" or result["ElectronicCommerceIndicator"] != "ThreeDSecure":
            return AuthenticationShape("not_fully_authenticated")
        if not _valid_auth_data(result["CardHolderAuthenticationData"]):
            return AuthenticationShape("invalid")
        if not re.fullmatch(r"2\.[0-9]+\.[0-9]+", result["ThreeDSecure_ProtocolVersion"]):
            return AuthenticationShape("invalid")
        if UUID(result["ThreeDSecure_DSTransID"]).int == 0:
            return AuthenticationShape("invalid")
        # Never mark browser-supplied evidence verified, even if JWT is present.
        fields = {key: result[key] for key in (
            "ElectronicCommerceIndicator", "CardHolderAuthenticationData",
            "ThreeDSecure_ProtocolVersion", "ThreeDSecure_DSTransID")}
        if result.get("CardHolderAuthenticationID"):
            if not _valid_auth_data(result["CardHolderAuthenticationID"]):
                return AuthenticationShape("invalid")
            fields["CardHolderAuthenticationID"] = result["CardHolderAuthenticationID"]
        return AuthenticationShape("unverified_shape", fields)
    except (ValueError, TypeError, KeyError, AttributeError):
        return AuthenticationShape("invalid")
