"""Provider-scoped offline agreement resolution; no production agreement writes."""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from .pricing import FeeQuote, IVeriPricingPolicy, Operation, quote


@dataclass(frozen=True)
class AgreementFixture:
    merchant_id: str
    agreement_id: str
    version: int
    status: Literal["draft", "approved", "retired"]
    effective_at: datetime
    policy: IVeriPricingPolicy
    approved_by: str | None = None
    approved_at: datetime | None = None
    provider: str = "iveri"

    def __post_init__(self):
        if not self.merchant_id or not self.agreement_id or self.version < 1:
            raise ValueError("Invalid agreement identity")
        if self.provider != "iveri" or self.status not in {"draft", "approved", "retired"}:
            raise ValueError("Invalid provider or agreement status")
        if self.effective_at.utcoffset() is None:
            raise ValueError("Timezone-aware effective date required")
        if self.status == "approved":
            if not self.approved_by or self.approved_at is None or self.approved_at.utcoffset() is None:
                raise ValueError("Approval evidence required")
            if self.approved_at > self.effective_at:
                raise ValueError("Backdated agreement not permitted in rehearsal")


@dataclass(frozen=True)
class CommercialQuote:
    merchant_id: str
    agreement_id: str | None
    agreement_version: int | None
    priced_at: datetime
    fees: FeeQuote
    policy: IVeriPricingPolicy
    provider: str = "iveri"
    posting_enabled: bool = False


def price_collection(*, merchant_id: str, operation: Operation, amount: Decimal,
                     provider_cost: Decimal, as_of: datetime,
                     agreements: tuple[AgreementFixture, ...] = ()) -> CommercialQuote:
    """Resolve an explicitly scoped synthetic agreement, then freeze the quote."""
    if not merchant_id or as_of.utcoffset() is None:
        raise ValueError("Merchant and timezone-aware quote date required")
    if any(a.merchant_id != merchant_id or a.provider != "iveri" for a in agreements):
        raise ValueError("Agreement scope mismatch")
    if len({a.version for a in agreements}) != len(agreements):
        raise ValueError("Duplicate agreement version")
    eligible = [a for a in agreements if a.status == "approved"
                and a.effective_at <= as_of and a.approved_at <= as_of]
    eligible.sort(key=lambda a: (a.effective_at, a.version), reverse=True)
    if len(eligible) > 1 and eligible[0].effective_at == eligible[1].effective_at:
        raise ValueError("Ambiguous effective agreements")
    selected = eligible[0] if eligible else None
    policy = selected.policy if selected else IVeriPricingPolicy()
    return CommercialQuote(merchant_id, selected.agreement_id if selected else None,
        selected.version if selected else None, as_of,
        quote(operation, amount, provider_cost, policy=policy), policy)
