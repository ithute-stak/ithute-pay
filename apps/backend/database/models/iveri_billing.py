"""Frozen offline statement previews; never invoices or receivables."""
from datetime import date, datetime
from sqlalchemy import BigInteger, CheckConstraint, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from database.base import Base, TimestampMixin, uuid_str


class IVeriBillingPreview(Base, TimestampMixin):
    __tablename__="iveri_billing_previews"
    id: Mapped[str]=mapped_column(String(36),primary_key=True,default=uuid_str)
    application_id: Mapped[str]=mapped_column(ForeignKey("applications.id",ondelete="RESTRICT"),nullable=False)
    revision: Mapped[int]=mapped_column(Integer,nullable=False,default=1)
    supersedes_id: Mapped[str | None]=mapped_column(ForeignKey("iveri_billing_previews.id",ondelete="RESTRICT",name="fk_iveri_billing_predecessor"),nullable=True)
    starts_on: Mapped[date]=mapped_column(Date,nullable=False)
    ends_on: Mapped[date]=mapped_column(Date,nullable=False)
    evidence_sha256: Mapped[str]=mapped_column(String(64),nullable=False)
    snapshot_json: Mapped[str]=mapped_column(Text,nullable=False)
    quoted_count: Mapped[int]=mapped_column(Integer,nullable=False)
    quoted_commission_minor: Mapped[int]=mapped_column(BigInteger,nullable=False)
    billable_minor: Mapped[int]=mapped_column(BigInteger,nullable=False,default=0)
    state: Mapped[str]=mapped_column(String(16),nullable=False,default="preview")
    __table_args__=(
        UniqueConstraint("application_id","starts_on","revision",name="uq_iveri_billing_month_revision"),
        UniqueConstraint("supersedes_id",name="uq_iveri_billing_predecessor"),
        CheckConstraint("(revision = 1 AND supersedes_id IS NULL) OR (revision BETWEEN 2 AND 100 AND supersedes_id IS NOT NULL AND supersedes_id <> id)",name="ck_iveri_billing_revision"),
        CheckConstraint("ends_on >= starts_on AND quoted_count BETWEEN 0 AND 10000 AND quoted_commission_minor >= 0",name="ck_iveri_billing_terms"),
        CheckConstraint("state = 'preview' AND billable_minor = 0",name="ck_iveri_billing_blocked"),
    )


class IVeriBillingReview(Base, TimestampMixin):
    """One independently reviewed submission per preview; no financial authority."""
    __tablename__="iveri_billing_reviews"
    preview_id: Mapped[str]=mapped_column(ForeignKey("iveri_billing_previews.id",ondelete="RESTRICT"),primary_key=True)
    evidence_sha256: Mapped[str]=mapped_column(String(64),nullable=False)
    submitted_by: Mapped[str]=mapped_column(String(36),nullable=False)
    reviewed_by: Mapped[str | None]=mapped_column(String(36),nullable=True)
    reviewed_at: Mapped[datetime | None]=mapped_column(DateTime(timezone=True),nullable=True)
    state: Mapped[str]=mapped_column(String(16),nullable=False,default="submitted")
    version: Mapped[int]=mapped_column(Integer,nullable=False,default=0)
    decision_reason: Mapped[str | None]=mapped_column(String(32),nullable=True)
    __table_args__=(
        CheckConstraint("(state = 'submitted' AND version = 0 AND reviewed_by IS NULL AND reviewed_at IS NULL AND decision_reason IS NULL) OR (state IN ('reviewed','rejected') AND version = 1 AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL AND reviewed_by <> submitted_by AND decision_reason IS NOT NULL)",name="ck_iveri_billing_review_state"),
        CheckConstraint("decision_reason IS NULL OR (state = 'reviewed' AND decision_reason = 'evidence_matched') OR (state = 'rejected' AND decision_reason IN ('history_changed','evidence_incomplete','other_discrepancy'))",name="ck_iveri_billing_review_reason"),
    )
