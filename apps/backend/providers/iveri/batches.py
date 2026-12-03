"""Offline single-merchant batch preparation; no upload or payment dispatch."""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
import re
from uuid import UUID

from .config import IVeriTestConfig
from .recurring import MandateFixture, build_recurring_fixture
from .pricing import FeeQuote, quote


@dataclass(frozen=True)
class BatchItem:
    installment_id: str
    mandate: MandateFixture = field(repr=False)
    customer_id: str
    amount: Decimal
    due_on: date
    reference: str
    trace: str
    provider_cost: Decimal


@dataclass(frozen=True)
class PreparedItem:
    installment_id: str
    request: dict = field(repr=False)
    fees: FeeQuote


@dataclass(frozen=True)
class BatchPlan:
    items: tuple[PreparedItem, ...] = field(repr=False)
    gross: Decimal
    commission: Decimal
    provider_cost: Decimal
    merchant_net: Decimal
    currency: str = "LSL"
    dispatch_enabled: bool = False


def prepare_batch(config: IVeriTestConfig, *, merchant_id: str, today: date,
                  items: tuple[BatchItem, ...]) -> BatchPlan:
    """All-or-nothing validation; fee estimates only; no durable reservation."""
    if not 1 <= len(items) <= 10000:
        raise ValueError("Batch must contain 1 to 10000 items")
    seen_ids, seen_refs, seen_traces, seen_tokens = set(), set(), set(), set()
    prepared = []
    for item in items:
        token = UUID(item.mandate.token.transaction_index)
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", item.installment_id):
            raise ValueError("Invalid installment identifier")
        if (item.installment_id in seen_ids or item.reference in seen_refs
                or item.trace in seen_traces or token in seen_tokens):
            raise ValueError("Duplicate installment, reference, trace or token")
        seen_ids.add(item.installment_id)
        seen_refs.add(item.reference)
        seen_traces.add(item.trace)
        seen_tokens.add(token)
        request = build_recurring_fixture(config, item.mandate,
            merchant_id=merchant_id, customer_id=item.customer_id,
            amount=item.amount, currency="LSL", due_on=item.due_on,
            today=today, kind="scheduled", reference=item.reference, trace=item.trace)
        fees = quote("batch", item.amount, item.provider_cost)
        prepared.append(PreparedItem(item.installment_id, request, fees))
    return BatchPlan(tuple(prepared),
        sum((item.fees.amount for item in prepared), Decimal("0.00")),
        sum((item.fees.commission for item in prepared), Decimal("0.00")),
        sum((item.fees.provider_cost for item in prepared), Decimal("0.00")),
        sum((item.fees.merchant_net for item in prepared), Decimal("0.00")))
