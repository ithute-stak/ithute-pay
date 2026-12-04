"""Card-specific offline orchestration adapter. Not a mobile-money PaymentProvider."""
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
import re
from uuid import UUID

from .accounting import JournalPreview, preview_collection
from .cards import CardToken, build_tokenized_cit, classify_debit
from .commercial import AgreementFixture, CommercialQuote, price_collection
from .config import IVeriTestConfig


@dataclass(frozen=True)
class CardCollectionPlan:
    merchant_id: str
    application_id: str
    source_id: str
    pricing: CommercialQuote
    request: dict = field(repr=False)
    dispatch_enabled: bool = False


@dataclass(frozen=True)
class CardReview:
    outcome: str
    journal_preview: JournalPreview | None = None
    posting_enabled: bool = False


class OfflineCardAdapter:
    """Composition of existing offline contracts; no database or network access."""
    def __init__(self, config: IVeriTestConfig, *, merchant_id: str, application_id: str):
        if not merchant_id or not application_id:
            raise ValueError("Merchant and internal application scope required")
        self._config = config
        self._merchant_id = merchant_id
        self._application_id = application_id

    def prepare(self, *, merchant_id: str, application_id: str, source_id: str,
                token: CardToken, amount: Decimal, provider_cost: Decimal,
                reference: str, trace: str, as_of: datetime,
                agreements: tuple[AgreementFixture, ...] = ()) -> CardCollectionPlan:
        if (merchant_id, application_id) != (self._merchant_id, self._application_id):
            raise ValueError("Card application scope mismatch")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", source_id):
            raise ValueError("Invalid source identity")
        pricing = price_collection(merchant_id=merchant_id, operation="card_collection",
            amount=amount, provider_cost=provider_cost, as_of=as_of, agreements=agreements)
        request = build_tokenized_cit(self._config, token, amount=amount, currency="LSL",
                                      reference=reference, trace=trace)
        return CardCollectionPlan(merchant_id, application_id, source_id, pricing, request)

    def inspect_fixture(self, plan: CardCollectionPlan, response: dict) -> CardReview:
        if ((plan.merchant_id, plan.application_id) != (self._merchant_id, self._application_id)
                or plan.dispatch_enabled):
            raise ValueError("Card application scope mismatch")
        tx = plan.request["Transaction"]
        if (UUID(tx["ApplicationID"]) != UUID(self._config.test_application_id)
                or UUID(plan.request["CertificateID"]) != UUID(self._config.certificate_id)
                or Decimal(tx["Amount"]) != plan.pricing.fees.amount * 100
                or tx["Currency"] != plan.pricing.fees.currency):
            raise ValueError("Request and pricing mismatch")
        result = classify_debit(plan.request, response)
        if result.outcome != "reported_approved":
            return CardReview(result.outcome)
        # A synthetic response cannot authorize a payment, settlement or ledger posting.
        journal = preview_collection(plan.pricing, merchant_id=plan.merchant_id,
                                     source_id=plan.source_id, mode="provider_direct")
        return CardReview("unverified_fixture_approval", journal)
