"""Offline tokenized card contract; no network, storage or payment authority."""
from dataclasses import dataclass, field
from decimal import Decimal, localcontext
import re
from uuid import UUID

from .config import IVeriTestConfig
from .contracts import test_envelope as _envelope, unambiguous_fields


def minor_units(amount: Decimal) -> str:
    if not isinstance(amount, Decimal) or not amount.is_finite() or not 0 < amount <= Decimal("99999999.99"):
        raise ValueError("Invalid payment amount")
    with localcontext() as ctx:
        ctx.prec = 32
        scaled = amount * 100
        if scaled != scaled.to_integral_value():
            raise ValueError("Fractional minor units are not supported")
        return str(int(scaled))


def _guid(value: str) -> str:
    parsed = UUID(value)
    if not parsed.int:
        raise ValueError("Zero UUID is not permitted")
    return "{" + str(parsed).upper() + "}"


@dataclass(frozen=True)
class CardToken:
    transaction_index: str = field(repr=False)
    masked_pan: str = field(repr=False)
    expiry: str = field(repr=False)

    def __post_init__(self):
        _guid(self.transaction_index)
        if not re.fullmatch(r"[0-9]{4}\.{4,11}[0-9]{4}", self.masked_pan):
            raise ValueError("Only provider-masked PAN is supported")
        if not re.fullmatch(r"(0[1-9]|1[0-2])[0-9]{2}", self.expiry):
            raise ValueError("Expected MMYY expiry")


def build_tokenized_cit(config: IVeriTestConfig, token: CardToken, *,
                        amount: Decimal, currency: str, reference: str,
                        trace: str) -> dict:
    """Offline non-3DS CIT fixture only; never dispatch without approval."""
    if type(config) is not IVeriTestConfig or config.live_enabled is not False or type(token) is not CardToken:
        raise ValueError("Validated test configuration and token required")
    if currency not in {"LSL", "ZAR"}:
        raise ValueError("Unsupported development currency")
    for value in (reference, trace):
        if not isinstance(value,str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", value):
            raise ValueError("Invalid transaction reference")
    result = _envelope(config.certificate_id, config.test_application_id, "Debit", {})
    result["Transaction"].update({
        "Amount": minor_units(amount), "Currency": currency,
        "MerchantReference": reference, "MerchantTrace": trace,
        "PAN": token.masked_pan, "ExpiryDate": token.expiry,
        "PANFormat": "TransactionIndex",
        "TransactionIndex": _guid(token.transaction_index),
        "CardHolderPresence": "CIT,COF,SecureChannel",
        "ElectronicCommerceIndicator": "SecureChannel",
    })
    return result


@dataclass(frozen=True)
class CardEvidence:
    outcome: str
    result_code: str | None = None
    request_id: str | None = field(default=None, repr=False)
    next_transaction_index: str | None = field(default=None, repr=False)


def classify_debit(request: dict, response: dict) -> CardEvidence:
    """Correlate gateway evidence; never authorize accounting or settlement."""
    try:
        if any(unambiguous_fields(envelope) & {"enquiry", "system", "security"}
               for envelope in (request, response)):
            return CardEvidence("unknown")
        sent = request["Transaction"]
        received = response["Transaction"]
        sent_fields = unambiguous_fields(sent)
        received_fields = unambiguous_fields(received)
        if (request["Direction"] != "Request" or sent["Mode"] != "Test"
                or sent["Command"] != "Debit" or response["Version"] != "2.0"
                or response["Direction"] != "Response"
                or received["Mode"].lower() != "test" or received["Command"] != "Debit"
                or UUID(sent["ApplicationID"]) != UUID(received["ApplicationID"])):
            return CardEvidence("unknown")
        for key in ("MerchantReference", "MerchantTrace", "Amount", "Currency"):
            if sent[key] != received[key]:
                return CardEvidence("unknown")
        # A shared application ID is not a submerchant identity. Reject a
        # contradictory or noncanonical identity if one is supplied; absence
        # of an echo does not establish provider-verified merchant attribution.
        if "merchantsubid" in sent_fields:
            if not isinstance(sent.get("MerchantSubID"), str) or not sent["MerchantSubID"].strip():
                return CardEvidence("unknown")
        if "merchantsubid" in received_fields:
            if (not isinstance(received.get("MerchantSubID"), str)
                    or received["MerchantSubID"] != sent.get("MerchantSubID")):
                return CardEvidence("unknown")
        result = received["Result"]
        unambiguous_fields(result)
        code = result["Code"]
        if not isinstance(code, str) or not re.fullmatch(r"[0-9]{1,3}", code) or result["Status"] not in ("-1","0","1"):
            return CardEvidence("unknown")
        if result["Status"] != "0" or code != "0":
            return CardEvidence("review_required", code)
        return CardEvidence("reported_approved", code,
                            _guid(received["RequestID"]), _guid(received["TransactionIndex"]))
    except (ValueError, TypeError, KeyError, AttributeError):
        return CardEvidence("unknown")
