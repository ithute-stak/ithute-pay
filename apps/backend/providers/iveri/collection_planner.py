"""Offline scheduled repayment planning only.

The lender's outstanding principal is not a card balance. No probing, automatic
retries, real mandate validation, reservations or payment execution occur here.
A durable, certified execution service must independently revalidate all terms.
"""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Literal
from .cards import minor_units
from .config import IVeriTestConfig
from .recurring import MandateFixture, build_recurring_fixture

MAX_MINOR=9999999999
AttemptState=Literal["none","pending","unknown","reported_approved","declined","reconciled_unpaid","reconciled_paid"]


@dataclass(frozen=True)
class RepaymentFixture:
    merchant_id: str
    customer_id: str
    currency: str
    due_on: date
    outstanding_minor: int
    installment_remaining_minor: int
    reserved_minor: int
    mandate_remaining_minor: int
    requested_minor: int
    partial_amount_allowed: bool=False
    prior_attempt: AttemptState="none"

    def __post_init__(self):
        if not self.merchant_id or not self.customer_id or self.currency!="LSL" or type(self.due_on) is not date:
            raise ValueError("Invalid repayment scope")
        for value in (self.outstanding_minor,self.installment_remaining_minor,self.reserved_minor,
                      self.mandate_remaining_minor,self.requested_minor):
            if type(value) is not int or not 0<=value<=MAX_MINOR:
                raise ValueError("Expected bounded minor-unit amounts")
        if not self.requested_minor or type(self.partial_amount_allowed) is not bool:
            raise ValueError("Invalid requested amount or partial amount permission")
        if self.prior_attempt not in {"none","pending","unknown","reported_approved","declined",
                                      "reconciled_unpaid","reconciled_paid"}:
            raise ValueError("Invalid prior attempt state")


@dataclass(frozen=True)
class CollectionDecision:
    outcome: str
    planned_minor: int=0
    request: dict | None=field(default=None,repr=False)
    source: str="offline_fixture"
    retry_authorized: bool=False
    execution_authorized: bool=False
    dispatch_enabled: bool=False
    posting_enabled: bool=False
    balance_known: bool=False


def plan_scheduled_repayment(config: IVeriTestConfig, mandate: MandateFixture,
                             repayment: RepaymentFixture, *, today: date,
                             expected_mandate_version: int, reference: str, trace: str):
    """Return a non-executable plan from synthetic lender-side amounts.

    Never choose amounts based on a card's unknown balance. A smaller amount
    may be planned only under explicit fixture terms permitting it.
    """
    if type(config) is not IVeriTestConfig or type(mandate) is not MandateFixture or type(repayment) is not RepaymentFixture:
        raise ValueError("Validated offline fixtures required")
    if type(today) is not date or type(expected_mandate_version) is not int or expected_mandate_version<0:
        raise ValueError("Invalid date or mandate version")
    if (repayment.merchant_id,repayment.customer_id)!=(mandate.merchant_id,mandate.customer_id) or repayment.currency!=mandate.currency:
        raise ValueError("Repayment outside mandate scope")
    if mandate.revoked or mandate.version!=expected_mandate_version:
        return CollectionDecision("mandate_unavailable")
    if not repayment.outstanding_minor or not repayment.installment_remaining_minor:
        return CollectionDecision("nothing_due")
    if repayment.prior_attempt in {"pending","unknown","reported_approved"} or repayment.reserved_minor:
        return CollectionDecision("reconcile_original")
    if repayment.prior_attempt=="reconciled_paid":
        return CollectionDecision("refresh_loan_balance")
    if repayment.prior_attempt!="none":
        return CollectionDecision("retry_not_authorized")
    if today!=repayment.due_on or today not in mandate.scheduled_dates or not mandate.starts_on<=today<=mandate.ends_on or "scheduled" not in mandate.allowed_kinds:
        return CollectionDecision("outside_authorized_schedule")
    amount=min(repayment.requested_minor,repayment.outstanding_minor,repayment.installment_remaining_minor,
               repayment.mandate_remaining_minor,int(minor_units(mandate.maximum_amount)))
    if amount<=0:
        return CollectionDecision("mandate_limit_reached")
    if amount<repayment.requested_minor and not repayment.partial_amount_allowed:
        return CollectionDecision("amount_change_requires_permission")
    if reference==trace:
        raise ValueError("Distinct reference and trace required")
    request=build_recurring_fixture(config,mandate,merchant_id=repayment.merchant_id,
        customer_id=repayment.customer_id,amount=Decimal(amount)/100,currency=repayment.currency,
        due_on=repayment.due_on,today=today,kind="scheduled",reference=reference,trace=trace)
    return CollectionDecision("offline_plan_prepared",amount,request)
