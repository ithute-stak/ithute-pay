"""Non-dispatchable iVeri transaction rehearsal records."""
from sqlalchemy import CheckConstraint, ForeignKey, Integer, BigInteger, String, Text, UniqueConstraint, DateTime, Numeric
from datetime import datetime
from decimal import Decimal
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
    credential_revision: Mapped[str | None] = mapped_column(String(64), nullable=True)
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


class IVeriAgreement(Base, TimestampMixin):
    __tablename__ = "iveri_agreements"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    merchant_id: Mapped[str] = mapped_column(ForeignKey("merchants.id"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    card_rate: Mapped[Decimal] = mapped_column(Numeric(7,4), nullable=False)
    recurring_rate: Mapped[Decimal] = mapped_column(Numeric(7,4), nullable=False)
    batch_rate: Mapped[Decimal] = mapped_column(Numeric(7,4), nullable=False)
    pos_rate: Mapped[Decimal] = mapped_column(Numeric(7,4), nullable=False)
    refund_fee: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)
    proposed_by: Mapped[str] = mapped_column(String(36), nullable=False)
    approved_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    __table_args__ = (
        UniqueConstraint("merchant_id","version",name="uq_iveri_agreement_version"),
        CheckConstraint("version > 0",name="ck_iveri_agreement_version"),
        CheckConstraint("status IN ('draft','approved','retired')",name="ck_iveri_agreement_status"),
        CheckConstraint("card_rate BETWEEN 0 AND 100 AND recurring_rate BETWEEN 0 AND 100 AND batch_rate BETWEEN 0 AND 100 AND pos_rate BETWEEN 0 AND 100 AND refund_fee >= 0",name="ck_iveri_agreement_rates"),
        CheckConstraint("(status = 'draft' AND approved_by IS NULL AND approved_at IS NULL) OR (status IN ('approved','retired') AND approved_by IS NOT NULL AND approved_at IS NOT NULL AND approved_by <> proposed_by)",name="ck_iveri_agreement_approval"),
    )


class IVeriCertificationRecord(Base, TimestampMixin):
    """Internal review record, not provider authorization."""
    __tablename__ = "iveri_certification_records"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    application_id: Mapped[str] = mapped_column(ForeignKey("applications.id"), nullable=False)
    credential_revision: Mapped[str] = mapped_column(String(64), nullable=False)
    requirement: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    submitted_by: Mapped[str] = mapped_column(String(36), nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="submitted")
    __table_args__ = (
        UniqueConstraint("application_id","credential_revision","requirement","evidence_sha256",name="uq_iveri_cert_evidence"),
        CheckConstraint("status IN ('submitted','reviewed','rejected')",name="ck_iveri_cert_status"),
        CheckConstraint("(status = 'submitted' AND reviewed_by IS NULL AND reviewed_at IS NULL) OR (status IN ('reviewed','rejected') AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL AND reviewed_by <> submitted_by)",name="ck_iveri_cert_review"),
    )


class IVeriJournalPreparation(Base, TimestampMixin):
    """One immutable rehearsal intent per draft; never a ledger journal."""
    __tablename__ = "iveri_journal_preparations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    draft_id: Mapped[str] = mapped_column(ForeignKey("iveri_transaction_drafts.id"), nullable=False, unique=True)
    snapshot_id: Mapped[str] = mapped_column(ForeignKey("iveri_pricing_snapshots.id"), nullable=False, unique=True)
    attempt_id: Mapped[str] = mapped_column(ForeignKey("iveri_attempts.id"), nullable=False, unique=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    commission_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    state: Mapped[str] = mapped_column(String(24), nullable=False, default="blocked")
    __table_args__ = (
        CheckConstraint("state = 'blocked'", name="ck_iveri_journal_blocked"),
        CheckConstraint("commission_minor >= 0", name="ck_iveri_journal_commission"),
    )


class IVeriRehearsalRecord(Base, TimestampMixin):
    """Single persisted offline lifecycle outcome per prepared attempt."""
    __tablename__ = "iveri_rehearsal_records"
    attempt_id: Mapped[str] = mapped_column(ForeignKey("iveri_attempts.id",ondelete="RESTRICT"),primary_key=True)
    preparation_id: Mapped[str] = mapped_column(ForeignKey("iveri_journal_preparations.id",ondelete="RESTRICT"),nullable=False,unique=True)
    fingerprint: Mapped[str] = mapped_column(String(64),nullable=False)
    debit_outcome: Mapped[str] = mapped_column(String(32),nullable=False)
    status_outcome: Mapped[str] = mapped_column(String(32),nullable=False)
    outcome: Mapped[str] = mapped_column(String(40),nullable=False)
    source: Mapped[str] = mapped_column(String(24),nullable=False,default="offline_fixture")
    __table_args__ = (
        CheckConstraint("source = 'offline_fixture'",name="ck_iveri_rehearsal_source"),
        CheckConstraint("debit_outcome IN ('unknown','reported_approved','review_required') AND status_outcome IN ('unknown','correlation_mismatch','review_required','unverified_reported_approval')",name="ck_iveri_rehearsal_observations"),
        CheckConstraint("(outcome = 'consistent_fixture_approval' AND debit_outcome = 'reported_approved' AND status_outcome = 'unverified_reported_approval') OR (outcome = 'ambiguous_debit_status_review' AND debit_outcome = 'unknown' AND status_outcome = 'unverified_reported_approval') OR (outcome = 'review_required' AND NOT (debit_outcome IN ('unknown','reported_approved') AND status_outcome = 'unverified_reported_approval'))",name="ck_iveri_rehearsal_outcome"),
    )


class IVeriEnvironmentProfile(Base, TimestampMixin):
    """Encrypted staging only; deliberately not an executable provider configuration."""
    __tablename__ = "iveri_environment_profiles"
    application_id: Mapped[str] = mapped_column(ForeignKey("applications.id",ondelete="RESTRICT"),primary_key=True)
    environment: Mapped[str] = mapped_column(String(16),nullable=False)
    ciphertext: Mapped[str] = mapped_column(Text,nullable=False)
    version: Mapped[int] = mapped_column(Integer,nullable=False,default=1)
    state: Mapped[str] = mapped_column(String(16),nullable=False,default="staged")
    __table_args__ = (
        CheckConstraint("environment IN ('sandbox','production')",name="ck_iveri_profile_environment"),
        CheckConstraint("version > 0 AND ((state = 'staged' AND ciphertext <> '') OR (state = 'revoked' AND ciphertext = ''))",name="ck_iveri_profile_staged"),
    )


class IVeriCommandClaim(Base, TimestampMixin):
    """Durable one-shot simulated Debit claim. Never a financial dispatch permit."""
    __tablename__="iveri_command_claims"
    attempt_id: Mapped[str]=mapped_column(ForeignKey("iveri_attempts.id",ondelete="RESTRICT"),primary_key=True)
    packet_sha256: Mapped[str]=mapped_column(String(64),nullable=False,unique=True)
    claim_id: Mapped[str]=mapped_column(String(36),nullable=False,unique=True)
    source: Mapped[str]=mapped_column(String(24),nullable=False,default="offline_fixture")
    state: Mapped[str]=mapped_column(String(24),nullable=False,default="claimed")
    outcome: Mapped[str | None]=mapped_column(String(24),nullable=True)
    result_code: Mapped[str | None]=mapped_column(String(3),nullable=True)
    __table_args__=(
        CheckConstraint("source = 'offline_fixture'",name="ck_iveri_command_claim_source"),
        CheckConstraint("(state = 'claimed' AND outcome IS NULL AND result_code IS NULL) OR (state = 'observed' AND outcome IS NOT NULL AND outcome IN ('reported_approved','review_required','unknown','correlation_mismatch'))",name="ck_iveri_command_claim_state"),
    )
