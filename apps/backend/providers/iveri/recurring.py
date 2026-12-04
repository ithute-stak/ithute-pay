"""Offline recurring mandate and token-chain rules; no scheduler or dispatch."""
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from .cards import CardToken, build_tokenized_cit, minor_units, classify_debit
from .config import IVeriTestConfig

Kind = Literal["scheduled", "unscheduled_recurring", "ad_hoc"]
INDICATORS = {
    "scheduled": "MIT,Recurring,SecureChannel",
    "unscheduled_recurring": "MIT,COF,Recurring,SecureChannel",
    "ad_hoc": "MIT,COF,SecureChannel",
}


@dataclass(frozen=True)
class MandateFixture:
    merchant_id: str
    customer_id: str
    consent_reference: str = field(repr=False)
    initial_application_id: str = field(repr=False)
    recurring_application_id: str = field(repr=False)
    token: CardToken = field(repr=False)
    currency: str
    maximum_amount: Decimal
    starts_on: date
    ends_on: date
    scheduled_dates: tuple[date, ...]
    allowed_kinds: frozenset[Kind] = frozenset({"scheduled"})
    revoked: bool = False
    version: int = 0

    def __post_init__(self):
        if not all((self.merchant_id, self.customer_id, self.consent_reference)):
            raise ValueError("Mandate fixture requires consent and ownership references")
        if UUID(self.initial_application_id) == UUID(self.recurring_application_id):
            raise ValueError("Separate recurring application ID required")
        minor_units(self.maximum_amount)
        if self.starts_on > self.ends_on or self.currency not in {"LSL", "ZAR"}:
            raise ValueError("Invalid mandate dates or currency")
        if not self.allowed_kinds or not self.allowed_kinds <= INDICATORS.keys():
            raise ValueError("Invalid collection kinds")
        if len(set(self.scheduled_dates)) != len(self.scheduled_dates):
            raise ValueError("Duplicate schedule dates")
        if any(not self.starts_on <= day <= self.ends_on for day in self.scheduled_dates):
            raise ValueError("Schedule outside mandate term")


def build_recurring_fixture(config: IVeriTestConfig, mandate: MandateFixture, *,
                            merchant_id: str, customer_id: str, amount: Decimal,
                            currency: str, due_on: date, today: date, kind: Kind,
                            reference: str, trace: str) -> dict:
    """Validate a hypothetical mandate; not proof of verified consent."""
    if mandate.revoked or (merchant_id, customer_id) != (mandate.merchant_id, mandate.customer_id):
        raise ValueError("Mandate unavailable")
    if UUID(config.test_application_id) != UUID(mandate.recurring_application_id):
        raise ValueError("Recurring application mismatch")
    if kind not in mandate.allowed_kinds or currency != mandate.currency:
        raise ValueError("Collection outside mandate scope")
    minor_units(amount)
    if amount > mandate.maximum_amount or not mandate.starts_on <= today <= mandate.ends_on:
        raise ValueError("Collection outside mandate limits")
    if today != due_on:
        raise ValueError("Collection date must match authorized due date")
    if kind == "scheduled" and due_on not in mandate.scheduled_dates:
        raise ValueError("Date not in authorized schedule")
    request = build_tokenized_cit(config, mandate.token, amount=amount,
                                  currency=currency, reference=reference, trace=trace)
    request["Transaction"]["CardHolderPresence"] = INDICATORS[kind]
    return request


def advance_fixture_chain(mandate: MandateFixture, *, expected_version: int,
                          request: dict, response: dict) -> MandateFixture:
    """Pure compare-and-swap proposal; durable locking and evidence verification pending."""
    if mandate.revoked or mandate.version != expected_version:
        raise ValueError("Stale or revoked mandate")
    sent = request["Transaction"]
    if (UUID(sent["TransactionIndex"]) != UUID(mandate.token.transaction_index)
            or UUID(sent["ApplicationID"]) != UUID(mandate.recurring_application_id)
            or sent["CardHolderPresence"] not in {INDICATORS[k] for k in mandate.allowed_kinds}
            or sent["PAN"] != mandate.token.masked_pan
            or sent["ExpiryDate"] != mandate.token.expiry
            or sent["Currency"] != mandate.currency
            or not 0 < Decimal(sent["Amount"]) <= Decimal(minor_units(mandate.maximum_amount))):
        raise ValueError("Token chain or mandate mismatch")
    evidence = classify_debit(request, response)
    if evidence.outcome != "reported_approved" or not evidence.next_transaction_index:
        raise ValueError("Uncertain payment: reconcile before advancing")
    if UUID(evidence.next_transaction_index) == UUID(mandate.token.transaction_index):
        raise ValueError("Token chain did not advance")
    return replace(mandate, token=replace(mandate.token,
                    transaction_index=evidence.next_transaction_index), version=mandate.version + 1)
