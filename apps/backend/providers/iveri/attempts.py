"""Internal offline attempt reservation from encrypted test configuration."""
import json
from uuid import UUID, uuid4
from sqlalchemy import select
from sqlalchemy.orm import Session
from database.models import ProviderConfiguration
from database.models.iveri import IVeriAttempt, IVeriTransactionDraft
from database.config.config import settings
from services.crypto_service import decrypt_local_secret
from .config import IVeriTestConfig
from .authentication import DigestCredentials
from .draft_service import _scope


def reserve_attempt(db: Session, *, merchant_id: str, application_id: str, draft_id: str):
    draft = db.scalar(select(IVeriTransactionDraft).where(
        IVeriTransactionDraft.id == draft_id,
        IVeriTransactionDraft.application_id == application_id,
        IVeriTransactionDraft.application_id.in_(_scope(merchant_id, application_id))
    ).with_for_update())
    if draft is None or draft.state != "draft":
        raise ValueError("Unavailable draft")
    if not settings.DATA_ENCRYPTION_KEY or len(settings.DATA_ENCRYPTION_KEY) < 32 or settings.DATA_ENCRYPTION_KEY == settings.SECRET_KEY:
        raise ValueError("Dedicated encryption key required")
    row = db.scalar(select(ProviderConfiguration).where(
        ProviderConfiguration.merchant_id == merchant_id,
        ProviderConfiguration.application_id == application_id,
        ProviderConfiguration.provider == "iveri",
        ProviderConfiguration.environment == "sandbox",
        ProviderConfiguration.mode == "disabled",
        ProviderConfiguration.enabled.is_(False)
    ).with_for_update())
    if row is None or not row.api_key_ciphertext:
        raise ValueError("Test configuration unavailable")
    try:
        data = json.loads(decrypt_local_secret(row.api_key_ciphertext))
        cfg = IVeriTestConfig(data["certificate_id"], data["test_application_id"])
        DigestCredentials(cfg, data["digest_secret"])
        provider_id = str(UUID(cfg.test_application_id))
    except Exception:
        raise ValueError("Invalid encrypted test configuration") from None
    existing = db.scalar(select(IVeriAttempt).where(IVeriAttempt.draft_id == draft.id))
    if existing:
        if existing.provider_application_id != provider_id:
            raise ValueError("Configuration changed after attempt reservation")
        return existing
    attempt = IVeriAttempt(draft_id=draft.id, provider_application_id=provider_id,
                          trace=uuid4().hex, state="prepared")
    db.add(attempt)
    db.flush()
    return attempt
