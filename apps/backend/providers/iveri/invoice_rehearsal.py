"""Pure synthetic invoice arithmetic; no provider, database or posting access."""
from dataclasses import dataclass, replace
from uuid import UUID

MAX_MINOR = 999999999999


def _amount(value):
    if type(value) is not int or not 0 < value <= MAX_MINOR:
        raise ValueError("Invalid positive minor-unit amount")
    return value


def _reference(value):
    if type(value) is not str:
        raise ValueError("Invalid synthetic reference")
    parsed = UUID(value)
    if not parsed.int or str(parsed) != value:
        raise ValueError("Invalid synthetic reference")
    return value


@dataclass(frozen=True)
class Payment:
    reference: str
    amount_minor: int


@dataclass(frozen=True)
class SyntheticInvoice:
    reference: str
    total_minor: int
    payments: tuple[Payment, ...] = ()

    def __post_init__(self):
        _reference(self.reference)
        _amount(self.total_minor)
        if type(self.payments) is not tuple:
            raise ValueError("Invalid payments")
        seen = set()
        for payment in self.payments:
            if type(payment) is not Payment:
                raise ValueError("Invalid payment")
            _reference(payment.reference)
            _amount(payment.amount_minor)
            if payment.reference in seen:
                raise ValueError("Duplicate reference")
            seen.add(payment.reference)
        if self.paid_minor > self.total_minor:
            raise ValueError("Overpayment")

    @property
    def paid_minor(self):
        return sum(p.amount_minor for p in self.payments)

    @property
    def outstanding_minor(self):
        return self.total_minor - self.paid_minor

    def record(self, reference, amount_minor):
        _reference(reference)
        _amount(amount_minor)
        for payment in self.payments:
            if payment.reference == reference:
                if payment.amount_minor != amount_minor:
                    raise ValueError("Conflicting payment reference")
                return self
        if amount_minor > self.outstanding_minor:
            raise ValueError("Overpayment")
        return replace(self, payments=self.payments + (Payment(reference, amount_minor),))

    def summary(self):
        return {
            "source": "synthetic_rehearsal",
            "currency": "LSL",
            "simulated_total_minor": self.total_minor,
            "simulated_paid_minor": self.paid_minor,
            "simulated_outstanding_minor": self.outstanding_minor,
            "simulated_state": ("paid" if not self.outstanding_minor else
                                "partial" if self.paid_minor else "unpaid"),
            "billable_minor": 0,
            "recognized_revenue_minor": 0,
            "invoice_issued": False,
            "posting_enabled": False,
            "execution_authorized": False,
        }
