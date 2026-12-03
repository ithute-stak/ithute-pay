"""Non-posting double-entry previews using existing IthutePay ledger account keys."""
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal
import re

from .commercial import CommercialQuote
from .pricing import quote

ZERO = Decimal("0.00")
Mode = Literal["provider_direct", "payfac_custody"]


@dataclass(frozen=True)
class JournalLinePreview:
    account: str
    debit: Decimal = ZERO
    credit: Decimal = ZERO


@dataclass(frozen=True)
class JournalPreview:
    merchant_id: str
    source_id: str
    reference: str
    currency: str
    mode: Mode
    agreement_id: str | None
    agreement_version: int | None
    lines: tuple[JournalLinePreview, ...]
    posting_enabled: bool = False


def preview_collection(pricing: CommercialQuote, *, merchant_id: str,
                       source_id: str, mode: Mode) -> JournalPreview:
    """Hypothetical successful collection. Never called by live ledger services.

    Direct mode assumes acquirer deducts its own cost and IthutePay invoices
    its commission separately. Custody mode assumes acquirer nets its fee
    from the amount owed to IthutePay for approved merchant settlement.
    """
    if pricing.provider != "iveri" or pricing.merchant_id != merchant_id or not merchant_id:
        raise ValueError("Commercial scope mismatch")
    if pricing.posting_enabled or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", source_id):
        raise ValueError("Invalid offline source")
    fees = pricing.fees
    if fees.operation not in {"card_collection", "recurring", "batch", "pos"}:
        raise ValueError("Only collection previews are supported")
    if fees != quote(fees.operation, fees.amount, fees.provider_cost,
                     currency=fees.currency, policy=pricing.policy):
        raise ValueError("Inconsistent commercial quote")
    if mode == "provider_direct":
        lines = (
            JournalLinePreview("gateway_fee_receivable", debit=fees.commission),
            JournalLinePreview("gateway_fee_revenue", credit=fees.commission),
        )
    elif mode == "payfac_custody":
        lines = (
            JournalLinePreview("provider_clearing", debit=fees.amount - fees.provider_cost),
            JournalLinePreview("merchant_payable", credit=fees.merchant_net),
            JournalLinePreview("gateway_fee_revenue", credit=fees.commission),
        )
    else:
        raise ValueError("Unknown settlement model")
    lines = tuple(line for line in lines if line.debit or line.credit)
    if any(line.debit < ZERO or line.credit < ZERO or (line.debit and line.credit) for line in lines):
        raise ValueError("Invalid journal line")
    if sum((line.debit for line in lines), ZERO) != sum((line.credit for line in lines), ZERO):
        raise ValueError("Unbalanced accounting preview")
    return JournalPreview(merchant_id, source_id, "iveri:collection:" + source_id,
                          fees.currency, mode, pricing.agreement_id, pricing.agreement_version, lines)
