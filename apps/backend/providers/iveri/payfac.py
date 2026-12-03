"""Offline submerchant contract rehearsal; no onboarding approval or dispatch."""
from copy import deepcopy
from dataclasses import dataclass, field
from uuid import UUID
import re

from .config import IVeriTestConfig

FIELDS = ("MerchantCity", "MerchantName", "MerchantRegion", "MerchantPostalCode",
          "MerchantSubID", "MerchantAddress", "MerchantCategoryCode")
COMMANDS = {"Debit", "Credit", "Authorisation", "AuthorisationReversal", "Void"}


@dataclass(frozen=True)
class SubmerchantFixture:
    merchant_id: str
    application_id: str = field(repr=False)
    sub_id: str
    name: str
    city: str
    region: str
    postal_code: str
    address: str
    category_code: str
    rehearsal_enabled: bool = False
    suspended: bool = False

    def __post_init__(self):
        if not self.merchant_id or not UUID(self.application_id).int:
            raise ValueError("Invalid merchant scope")
        for value in (self.sub_id, self.name, self.city, self.region,
                      self.postal_code, self.address):
            if not isinstance(value, str) or not value.strip() or not value.isprintable() or len(value) > 64:
                raise ValueError("Incomplete or invalid submerchant metadata")
        if not re.fullmatch(r"[0-9]{4}", self.category_code) or self.category_code == "0000":
            raise ValueError("Invalid merchant category code")


def attach_submerchant(config: IVeriTestConfig, profile: SubmerchantFixture, *,
                       merchant_id: str, request: dict) -> dict:
    """Attach metadata to a test fixture only; not proof of compliance or approval."""
    if profile.rehearsal_enabled is not True or profile.suspended or merchant_id != profile.merchant_id:
        raise ValueError("Submerchant unavailable")
    if UUID(profile.application_id) != UUID(config.test_application_id):
        raise ValueError("Application mismatch")
    if request.get("Direction") != "Request" or request.get("ProductType") != "Enterprise":
        raise ValueError("Invalid request")
    tx = request["Transaction"]
    if (tx.get("Mode") != "Test" or tx.get("Command") not in COMMANDS
            or UUID(tx["ApplicationID"]) != UUID(config.test_application_id)
            or UUID(request["CertificateID"]) != UUID(config.certificate_id)):
        raise ValueError("Unapproved test contract")
    if any(key.casefold() in {field.casefold() for field in FIELDS} for key in tx):
        raise ValueError("Caller-supplied submerchant metadata prohibited")
    result = deepcopy(request)
    result["Transaction"].update(dict(zip(FIELDS, (profile.city, profile.name, profile.region,
        profile.postal_code, profile.sub_id, profile.address, profile.category_code))))
    return result
