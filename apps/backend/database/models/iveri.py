"""Non-dispatchable iVeri transaction rehearsal records."""
from sqlalchemy import CheckConstraint, ForeignKey, Integer, BigInteger, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from database.base import Base, TimestampMixin, uuid_str


class IVeriTransactionDraft(Base, TimestampMixin):
    __tablename__ = "iveri_transaction_drafts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    application_id: Mapped[str] = mapped_column(ForeignKey("applications.id"), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    reference: Mapped[str] = mapped_column(String(64), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="LSL")
    state: Mapped[str] = mapped_column(String(24), nullable=False, default="draft")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    __table_args__ = (
        UniqueConstraint("application_id", "idempotency_key", name="uq_iveri_draft_idempotency"),
        UniqueConstraint("application_id", "reference", name="uq_iveri_draft_reference"),
        CheckConstraint("amount_minor > 0 AND amount_minor <= 9999999999", name="ck_iveri_draft_amount"),
        CheckConstraint("currency = 'LSL'", name="ck_iveri_draft_currency"),
        CheckConstraint("state IN ('draft','review','cancelled')", name="ck_iveri_draft_state"),
        CheckConstraint("version >= 0", name="ck_iveri_draft_version"),
    )


class IVeriNotificationReceipt(Base, TimestampMixin):
    __tablename__ = "iveri_notification_receipts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    draft_id: Mapped[str] = mapped_column(ForeignKey("iveri_transaction_drafts.id"), nullable=False)
    provider_identity: Mapped[str] = mapped_column(String(73), nullable=False, unique=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    outcome: Mapped[str] = mapped_column(String(24), nullable=False)
    conflict_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    __table_args__ = (
        CheckConstraint("outcome IN ('unverified_success','unverified_review')", name="ck_iveri_receipt_outcome"),
        CheckConstraint("conflict_count >= 0", name="ck_iveri_receipt_conflicts"),
    )


class IVeriAttempt(Base, TimestampMixin):
    __tablename__ = "iveri_attempts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    draft_id: Mapped[str] = mapped_column(ForeignKey("iveri_transaction_drafts.id"), nullable=False, unique=True)
    provider_application_id: Mapped[str] = mapped_column(String(36), nullable=False)
    trace: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    state: Mapped[str] = mapped_column(String(24), nullable=False, default="prepared")
    __table_args__ = (
        CheckConstraint("state = 'prepared'", name="ck_iveri_attempt_prepared"),
    )


class IVeriVerificationObservation(Base, TimestampMixin):
    """Append-only rehearsal evidence; never an authorization to post."""
    __tablename__ = "iveri_verification_observations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    attempt_id: Mapped[str] = mapped_column(ForeignKey("iveri_attempts.id"), nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    code: Mapped[str | None] = mapped_column(String(3), nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    source: Mapped[str] = mapped_column(String(24), nullable=False, default="offline_fixture")
    __table_args__ = (
        CheckConstraint("source = 'offline_fixture'", name="ck_iveri_observation_source"),
        CheckConstraint("outcome IN ('unknown','correlation_mismatch','review_required','unverified_reported_approval')", name="ck_iveri_observation_outcome"),
    )


class IVeriPricingSnapshot(Base, TimestampMixin):
    """Frozen offline card collection quote; not settlement evidence."""
    __tablename__ = "iveri_pricing_snapshots"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    draft_id: Mapped[str] = mapped_column(ForeignKey("iveri_transaction_drafts.id"), nullable=False, unique=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    provider_cost_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    commission_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    rate: Mapped[str] = mapped_column(String(80), nullable=False)
    agreement_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    agreement_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(24), nullable=False, default="offline_fixture")
    __table_args__ = (
        CheckConstraint("amount_minor > 0 AND amount_minor <= 9999999999", name="ck_iveri_snapshot_amount"),
        CheckConstraint("provider_cost_minor >= 0 AND commission_minor >= 0 AND provider_cost_minor + commission_minor <= amount_minor", name="ck_iveri_snapshot_fees"),
        CheckConstraint("(agreement_id IS NULL AND agreement_version IS NULL) OR (agreement_id IS NOT NULL AND agreement_version IS NOT NULL AND agreement_version > 0)", name="ck_iveri_snapshot_agreement"),
        CheckConstraint("source = 'offline_fixture'", name="ck_iveri_snapshot_source"),
    )
