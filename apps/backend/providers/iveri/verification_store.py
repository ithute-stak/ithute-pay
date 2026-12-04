"""Persist mock-only observations, without granting financial authority."""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID
import httpx
from .status_verification import StatusEvidence
from sqlalchemy import select
from sqlalchemy.orm import Session
from database.models import ProviderConfiguration
from database.models.iveri import IVeriAttempt, IVeriTransactionDraft, IVeriVerificationObservation
from database.config.config import settings
from .credential_binding import open_credentials, credential_revision
from .draft_service import _scope
from .status_verification import rehearse_status


@dataclass(frozen=True)
class PostingEligibility:
    eligible: bool = False
    reason: str = "certified_provider_verification_unavailable"


def posting_eligibility() -> PostingEligibility:
    """There is intentionally no path from fixture evidence to the ledger."""
    return PostingEligibility()


def observe_fixture(db: Session, *, merchant_id: str, application_id: str,
                    draft_id: str, now: datetime, transport: httpx.MockTransport):
    if not isinstance(transport, httpx.MockTransport):
        raise ValueError("Only offline transport is permitted")
    draft = db.scalar(select(IVeriTransactionDraft).where(
        IVeriTransactionDraft.id == draft_id,
        IVeriTransactionDraft.application_id == application_id,
        IVeriTransactionDraft.application_id.in_(_scope(merchant_id, application_id))).with_for_update().execution_options(populate_existing=True))
    if draft is None or draft.state == "cancelled":
        raise ValueError("Unavailable draft")
    attempt = db.scalar(select(IVeriAttempt).where(IVeriAttempt.draft_id == draft.id))
    if attempt is None:
        raise ValueError("Reserved attempt required")
    if not settings.DATA_ENCRYPTION_KEY or len(settings.DATA_ENCRYPTION_KEY) < 32 or settings.DATA_ENCRYPTION_KEY == settings.SECRET_KEY:
        raise ValueError("Dedicated encryption key required")
    cfg = db.scalar(select(ProviderConfiguration).where(
        ProviderConfiguration.merchant_id == merchant_id,
        ProviderConfiguration.application_id == application_id,
        ProviderConfiguration.provider == "iveri",
        ProviderConfiguration.environment == "sandbox",
        ProviderConfiguration.mode == "disabled",
        ProviderConfiguration.enabled.is_(False)).with_for_update())
    if cfg is None or not cfg.api_key_ciphertext:
        raise ValueError("Test configuration unavailable")
    try:
        credentials = open_credentials(cfg.api_key_ciphertext, merchant_id=merchant_id, application_id=application_id)
        if (UUID(credentials.config.test_application_id) != UUID(attempt.provider_application_id)
                or attempt.credential_revision != credential_revision(cfg.api_key_ciphertext)):
            raise ValueError("Application mismatch")
    except Exception:
        raise ValueError("Invalid test configuration") from None
    # A previous correlated fixture response may establish a local identity,
    # but it can never establish authentic payment authority.
    previous = db.scalars(select(IVeriVerificationObservation.request_id).where(
        IVeriVerificationObservation.attempt_id == attempt.id,
        IVeriVerificationObservation.request_id.is_not(None)).distinct()).all()
    if len(previous) > 1:
        evidence = StatusEvidence("correlation_mismatch")
    else:
        evidence = rehearse_status(credentials, reference=draft.reference, trace=attempt.trace,
            amount=Decimal(draft.amount_minor)/100, now=now, transport=transport,
            expected_request_id=previous[0] if previous else None)
    row = IVeriVerificationObservation(attempt_id=attempt.id, outcome=evidence.outcome,
        code=evidence.code, request_id=evidence.request_id, source="offline_fixture")
    db.add(row)
    db.flush()
    return row
