"""Offline DiVert payment link contracts. Never issue or publish real links."""
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
import re
from urllib.parse import urlsplit
from uuid import UUID

from .cards import minor_units
from .config import IVeriTestConfig
from .pricing import FeeQuote, quote


@dataclass(frozen=True)
class PaymentLinkPlan:
    merchant_id: str
    expires_on: date
    request: dict = field(repr=False)
    fees: FeeQuote
    dispatch_enabled: bool = False


def _guid(value: str) -> str:
    return "{" + str(UUID(value)).upper() + "}"


def build_link_plan(config: IVeriTestConfig, *, merchant_id: str,
                    amount: Decimal, reference: str, cardholder_name: str,
                    description: str, today: date, expires_on: date,
                    provider_cost: Decimal) -> PaymentLinkPlan:
    """Prepare a hypothetical LSL request, with no provider email delivery."""
    if not merchant_id or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", reference):
        raise ValueError("Invalid merchant or reference")
    if not today < expires_on <= today + timedelta(days=30):
        raise ValueError("Rehearsal link expiry must be within 30 days")
    for value, limit in ((cardholder_name, 50), (description, 250)):
        if not value.strip() or len(value) > limit or not value.isprintable():
            raise ValueError("Invalid payment description or name")
    request = {"Version": "2.0", "CertificateID": _guid(config.certificate_id),
               "ProductType": "Enterprise", "ProductVersion": "WebAPI",
               "Direction": "Request", "Enquiry": {
                   "ApplicationID": _guid(config.test_application_id),
                   "Command": "RequestForDebit", "Mode": "Test",
                   "Amount": minor_units(amount), "Currency": "LSL",
                   "MerchantReference": reference, "CardholderName": cardholder_name,
                   "OrderDescription": description, "CreateTransactionUrl": True,
                   "RequestExpiryDate": expires_on.strftime("%Y%m%d")}}
    return PaymentLinkPlan(merchant_id, expires_on, request,
                           quote("card_collection", amount, provider_cost))


@dataclass(frozen=True)
class LinkEvidence:
    outcome: str
    candidate_url: str | None = field(default=None, repr=False)


def inspect_link_response(plan: PaymentLinkPlan, response: dict, *,
                          approved_host: str, today: date) -> LinkEvidence:
    """Inspect a synthetic response; URL approval and wire schema need certification."""
    if type(plan) is not PaymentLinkPlan or type(today) is not date or plan.dispatch_enabled is not False:
        return LinkEvidence("review_required")
    if today >= plan.expires_on:
        return LinkEvidence("expired")
    try:
        sent, received = plan.request["Enquiry"], response["Enquiry"]
        if (response["Version"] != "2.0" or response["Direction"] != "Response"
                or received["Command"] != "RequestForDebit"
                or received["Mode"].lower() != "test"
                or UUID(received["ApplicationID"]) != UUID(sent["ApplicationID"])
                or any(received[k] != sent[k] for k in ("Amount", "Currency", "MerchantReference"))
                or received["Result"]["Status"] != "0" or received["Result"]["Code"] != "0"):
            return LinkEvidence("review_required")
        url = received["TransactionUrl"]
        if not isinstance(url, str) or len(url) > 225 or not url.isascii() or any(ord(c) <= 32 or ord(c) == 127 for c in url) or "\\" in url:
            return LinkEvidence("review_required")
        parts = urlsplit(url)
        if (parts.scheme != "https" or parts.hostname != approved_host
                or parts.username is not None or parts.password is not None
                or parts.port not in (None, 443) or parts.fragment or not parts.path or not parts.netloc.isascii()
                or parts.netloc.lower() not in {approved_host, approved_host + ":443"}):
            return LinkEvidence("review_required")
        return LinkEvidence("unverified_link_candidate", url)
    except (ValueError, TypeError, KeyError, AttributeError):
        return LinkEvidence("review_required")
