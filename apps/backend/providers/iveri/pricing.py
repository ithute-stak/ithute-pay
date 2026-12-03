"""Non-posting iVeri commercial quotes; provider costs must be supplied explicitly."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

Operation = Literal["card_collection", "recurring", "batch", "pos", "refund"]
CENT = Decimal("0.01")


def _money(value: Decimal) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise ValueError("Expected a finite nonnegative Decimal")
    if value != value.quantize(CENT):
        raise ValueError("Amount must have at most two decimal places")
    return value.quantize(CENT)


@dataclass(frozen=True)
class IVeriPricingPolicy:
    card_collection_percent: Decimal = Decimal("1")
    recurring_percent: Decimal = Decimal("1")
    batch_percent: Decimal = Decimal("1")
    pos_percent: Decimal = Decimal("0.75")
    refund_fee_lsl: Decimal = Decimal("5")
    pass_through_provider_cost: bool = True
    live_enabled: bool = False

    def __post_init__(self):
        for rate in (self.card_collection_percent, self.recurring_percent,
                     self.batch_percent, self.pos_percent):
            if not isinstance(rate, Decimal) or not rate.is_finite() or not 0 <= rate <= 100:
                raise ValueError("Invalid commission rate")
        _money(self.refund_fee_lsl)
        if self.pass_through_provider_cost is not True or self.live_enabled is not False:
            raise ValueError("Phase one requires pass-through costs and disabled live processing")


@dataclass(frozen=True)
class FeeQuote:
    operation: Operation
    currency: str
    amount: Decimal
    provider_cost: Decimal
    commission: Decimal
    total_fee: Decimal
    merchant_net: Decimal | None


def quote(operation: Operation, amount: Decimal, provider_cost: Decimal,
          *, currency: str = "LSL", policy: IVeriPricingPolicy = IVeriPricingPolicy()) -> FeeQuote:
    """Quote only, not a settlement or ledger posting. Costs exclude tax."""
    if currency != "LSL":
        raise ValueError("Phase one quotes are LSL only")
    amount, provider_cost = _money(amount), _money(provider_cost)
    if amount <= 0:
        raise ValueError("Amount must be positive")
    rates = {"card_collection": policy.card_collection_percent,
             "recurring": policy.recurring_percent, "batch": policy.batch_percent,
             "pos": policy.pos_percent}
    if operation == "refund":
        commission = policy.refund_fee_lsl
    elif operation in rates:
        commission = (amount * rates[operation] / 100).quantize(CENT, rounding=ROUND_HALF_UP)
    else:
        raise ValueError("Unsupported iVeri operation")
    total = provider_cost + commission
    if operation != "refund" and total > amount:
        raise ValueError("Fees exceed collection amount")
    return FeeQuote(operation, currency, amount, provider_cost, commission, total,
                    None if operation == "refund" else amount - total)
