"""Read-only recovery of existing locally persisted payment resource identities.

An idempotency record is not proof of a provider result. Never execute, retry,
refresh, decrypt or return stored request/response payloads from this service.
"""
from typing import Literal

from sqlalchemy import select

from database.models import (
    CheckoutSession, IdempotencyRecord, Mandate, MandateCharge, PaymentIntent,
    PaymentLink, Payout, ProviderTransaction, Reversal, Transfer,
)
from services.mandates import is_rehearsal_mandate

RecoveryKind = Literal[
    "payment_intent", "payout", "checkout_session", "payment_link",
    "transfer", "mandate", "mandate_charge", "reversal",
]
# Match the existing create operations, not arbitrary caller-supplied model names.
RECOVERY_MODELS = {
    "payment_intent": ("payment_intent.create", PaymentIntent),
    "payout": ("payout.create", Payout),
    "checkout_session": ("checkout.create", CheckoutSession),
    "payment_link": ("payment_link.create", PaymentLink),
    "transfer": ("transfer.create", Transfer),
    "mandate": ("mandate.create", Mandate),
    "mandate_charge": ("mandate.charge", MandateCharge),
    "reversal": ("reversal.create", Reversal),
}


def recover_payment(db, *, merchant_id: str, application_id: str,
                    resource_type: RecoveryKind, key: str) -> dict | None:
    operation, model = RECOVERY_MODELS[resource_type]
    record = db.scalar(select(IdempotencyRecord).where(
        IdempotencyRecord.application_id == application_id,
        IdempotencyRecord.key == key,
        IdempotencyRecord.operation == operation,
        IdempotencyRecord.resource_type == resource_type,
    ))
    if record is None or not record.resource_id:
        return None

    def owned(cls, identifier):
        return db.scalar(select(cls).where(
            cls.id == identifier, cls.application_id == application_id,
            cls.merchant_id == merchant_id,
        ))

    row = owned(model, record.resource_id)
    if row is None or (resource_type == "mandate" and is_rehearsal_mandate(row)):
        return None
    parent_id = None
    if resource_type == "mandate_charge":
        mandate = owned(Mandate, row.mandate_id)
        if mandate is None or is_rehearsal_mandate(mandate):
            return None
        parent_id = mandate.public_id
    elif resource_type == "reversal":
        transaction = owned(ProviderTransaction, row.provider_transaction_id)
        if transaction is None:
            return None
        parent_id = transaction.id

    amount = getattr(row, "amount", None)
    return {
        "schema_version": "1.0",
        "merchant_id": merchant_id,
        "application_id": application_id,
        "resource_type": resource_type,
        "public_id": row.public_id,
        "parent_id": parent_id,
        "status": row.status,
        "amount": str(amount) if amount is not None else None,
        "currency": getattr(row, "currency", None),
        "source": "local_idempotency_record",
        "provider_queried": False,
        "financial_evidence": False,
        "retry_authorized": False,
    }
