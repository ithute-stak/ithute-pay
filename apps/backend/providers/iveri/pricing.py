"""Non-posting iVeri commercial quotes; provider costs must be supplied explicitly."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation, localcontext
from typing import Literal

Operation = Literal["card_collection", "recurring", "batch", "pos", "refund"]
CENT = Decimal("0.01")
MAX_PRINCIPAL = Decimal("99999999.99")
MAX_REFUND_FEE = Decimal("9999999999.99")
RATE_STEP = Decimal("0.0001")


def _money(value: Decimal, maximum: Decimal = MAX_PRINCIPAL) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite() or not 0 <= value <= maximum:
        raise ValueError("Expected a bounded finite nonnegative Decimal")
    try:
        with localcontext() as ctx:
            ctx.prec = 32
            normalized = value.quantize(CENT)
    except InvalidOperation:
        raise ValueError("Invalid monetary precision") from None
    if value != normalized:
        raise ValueError("Amount must have at most two decimal places")
    return normalized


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
            with localcontext() as ctx:
                ctx.prec = 32
                if rate != rate.quantize(RATE_STEP):
                    raise ValueError("Commission rate exceeds four decimal places")
        _money(self.refund_fee_lsl, MAX_REFUND_FEE)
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
    if type(policy) is not IVeriPricingPolicy:
        raise ValueError("Validated pricing policy required")
    if currency != "LSL":
        raise ValueError("Phase one quotes are LSL only")
    amount, provider_cost = _money(amount), _money(provider_cost)
    if amount <= 0:
        raise ValueError("Amount must be positive")
    rates = {"card_collection": policy.card_collection_percent,
             "recurring": policy.recurring_percent, "batch": policy.batch_percent,
             "pos": policy.pos_percent}
    if operation == "refund":
        commission = _money(policy.refund_fee_lsl, MAX_REFUND_FEE)
    elif operation in rates:
        with localcontext() as ctx:
            ctx.prec = 32
            commission = (amount * rates[operation] / 100).quantize(CENT, rounding=ROUND_HALF_UP)
    else:
        raise ValueError("Unsupported iVeri operation")
    with localcontext() as ctx:
        ctx.prec = 32
        total = provider_cost + commission
        if operation != "refund" and total > amount:
            raise ValueError("Fees exceed collection amount")
        return FeeQuote(operation, currency, amount, provider_cost, commission, total,
                        None if operation == "refund" else amount - total)
