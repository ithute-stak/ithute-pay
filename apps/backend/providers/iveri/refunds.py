"""Offline linked refund and cancellation planning. No dispatch or ledger mutation."""
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal
from uuid import UUID
import re

from .cards import minor_units
from .config import IVeriTestConfig
from .pricing import FeeQuote, quote


@dataclass(frozen=True)
class OriginalFixture:
    merchant_id: str
    application_id: str = field(repr=False)
    transaction_index: str = field(repr=False)
    request_id: str = field(repr=False)
    merchant_trace: str
    currency: str
    amount: Decimal
    state: Literal["captured", "authorized"]
    refunded: Decimal = Decimal("0")
    pending_refunds: Decimal = Decimal("0")

    def __post_init__(self):
        if not self.merchant_id or self.currency != "LSL" or self.state not in {"captured", "authorized"}:
            raise ValueError("Invalid original fixture")
        minor_units(self.amount)
        for value in (self.application_id, self.transaction_index, self.request_id):
            if not UUID(value).int:
                raise ValueError("Nonzero identifier required")
        for value in (self.refunded, self.pending_refunds):
            if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
                raise ValueError("Invalid refund balance")
            if value:
                minor_units(value)
        if self.refunded + self.pending_refunds > self.amount:
            raise ValueError("Refund balance exceeds original")


@dataclass(frozen=True)
class CancellationPlan:
    request: dict = field(repr=False)
    fees: FeeQuote | None = None
    dispatch_enabled: bool = False


def _guid(value: str) -> str:
    return "{" + str(UUID(value)).upper() + "}"


def _request(config, original, merchant_id, command):
    if merchant_id != original.merchant_id or UUID(config.test_application_id) != UUID(original.application_id):
        raise ValueError("Original payment outside merchant/application scope")
    return {"Version": "2.0", "CertificateID": _guid(config.certificate_id),
            "ProductType": "Enterprise", "ProductVersion": "WebAPI", "Direction": "Request",
            "Transaction": {"ApplicationID": _guid(config.test_application_id),
                            "Command": command, "Mode": "Test"}}


def plan_refund(config: IVeriTestConfig, original: OriginalFixture, *,
                merchant_id: str, amount: Decimal, provider_cost: Decimal,
                reference: str, trace: str) -> CancellationPlan:
    if original.state != "captured":
        raise ValueError("Refund requires captured payment")
    minor_units(amount)
    if amount > original.amount - original.refunded - original.pending_refunds:
        raise ValueError("Refund exceeds available principal")
    for value in (reference, trace):
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", value):
            raise ValueError("Invalid refund reference")
    if trace == original.merchant_trace:
        raise ValueError("Refund requires a distinct trace")
    request = _request(config, original, merchant_id, "Credit")
    request["Transaction"].update(Amount=minor_units(amount), MerchantReference=reference,
                                  MerchantTrace=trace, TransactionIndex=_guid(original.transaction_index))
    return CancellationPlan(request, quote("refund", amount, provider_cost))


def plan_authorisation_reversal(config: IVeriTestConfig, original: OriginalFixture, *,
                                merchant_id: str) -> CancellationPlan:
    if original.state != "authorized" or original.refunded or original.pending_refunds:
        raise ValueError("Only outstanding authorization can be released")
    request = _request(config, original, merchant_id, "AuthorisationReversal")
    request["Transaction"]["TransactionIndex"] = _guid(original.transaction_index)
    return CancellationPlan(request)


def plan_void(config: IVeriTestConfig, original: OriginalFixture, *,
              merchant_id: str) -> CancellationPlan:
    if original.refunded or original.pending_refunds:
        raise ValueError("Refund activity requires reconciliation before void")
    request = _request(config, original, merchant_id, "Void")
    request["Transaction"]["OriginalRequestID"] = _guid(original.request_id)
    return CancellationPlan(request)
