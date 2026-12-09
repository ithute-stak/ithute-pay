"""Non-financial merchant certification references and immutable review events."""
from datetime import date, datetime

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from database.base import Base, utcnow, uuid_str


class MpesaCertificationEvidence(Base):
    __tablename__ = "mpesa_certification_evidence"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    merchant_id: Mapped[str] = mapped_column(ForeignKey("merchants.id", ondelete="RESTRICT"), nullable=False)
    application_id: Mapped[str] = mapped_column(ForeignKey("applications.id", ondelete="RESTRICT"), nullable=False)
    environment: Mapped[str] = mapped_column(String(20), nullable=False)
    profile_binding: Mapped[str] = mapped_column(String(64), nullable=False)
    request_key: Mapped[str] = mapped_column(String(36), nullable=False)
    product: Mapped[str] = mapped_column(String(32), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_reference: Mapped[str] = mapped_column(String(100), nullable=False)
    restrictions_reference: Mapped[str | None] = mapped_column(String(100))
    issued_on: Mapped[date] = mapped_column(Date, nullable=False)
    expires_on: Mapped[date | None] = mapped_column(Date)
    submitted_by: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    __table_args__ = (
        UniqueConstraint("merchant_id", "application_id", "environment", "request_key", name="uq_mpesa_cert_request"),
        UniqueConstraint("merchant_id", "application_id", "environment", "profile_binding", "product", "category", "provider_reference", name="uq_mpesa_cert_reference"),
        CheckConstraint("environment IN ('sandbox','production')", name="ck_mpesa_cert_env"),
        CheckConstraint("product IN ('collection','reversal','query','payout','transfer','authorization','direct_debit')", name="ck_mpesa_cert_product"),
        CheckConstraint("category IN ('credentials','product_permission','certification_result','operational_restrictions')", name="ck_mpesa_cert_category"),
        CheckConstraint("expires_on IS NULL OR expires_on >= issued_on", name="ck_mpesa_cert_dates"),
        Index("ix_mpesa_cert_scope", "merchant_id", "application_id", "environment", "id"),
    )


class MpesaCertificationReview(Base):
    __tablename__ = "mpesa_certification_reviews"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    evidence_id: Mapped[str] = mapped_column(ForeignKey("mpesa_certification_evidence.id", ondelete="RESTRICT"), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(String(32), nullable=False)
    reviewed_by: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    __table_args__ = (
        UniqueConstraint("evidence_id", "revision", name="uq_mpesa_cert_review_revision"),
        CheckConstraint("(revision = 1 AND decision IN ('accepted_for_local_review','rejected')) OR (revision = 2 AND decision IN ('revoked','superseded'))", name="ck_mpesa_cert_review_transition"),
        CheckConstraint("reason IN ('reference_checked','reference_invalid','scope_mismatch','expired','provider_withdrawn','replaced','other')", name="ck_mpesa_cert_review_reason"),
    )
