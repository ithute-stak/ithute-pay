"""Immutable direct B2B request and review records; no dispatch or ledger state."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from database.base import Base, TimestampMixin, uuid_str


class MpesaDirectB2BRequest(Base, TimestampMixin):
    __tablename__ = "mpesa_direct_b2b_requests"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    company_id: Mapped[str] = mapped_column(ForeignKey("merchants.id", ondelete="RESTRICT"), nullable=False)
    application_id: Mapped[str] = mapped_column(ForeignKey("applications.id", ondelete="RESTRICT"), nullable=False)
    master_id: Mapped[str] = mapped_column(ForeignKey("merchants.id", ondelete="RESTRICT"), nullable=False)
    environment: Mapped[str] = mapped_column(String(20), nullable=False)
    direction: Mapped[str] = mapped_column(String(24), nullable=False)
    purpose: Mapped[str] = mapped_column(String(24), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="LSL")
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_reference: Mapped[str] = mapped_column(String(100), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(80), nullable=False)
    sender_shortcode: Mapped[str] = mapped_column(String(12), nullable=False)
    recipient_shortcode: Mapped[str] = mapped_column(String(12), nullable=False)
    request_snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    review_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending_review")
    requested_by: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    review_reference: Mapped[str | None] = mapped_column(String(100), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("company_id", "application_id", "idempotency_key", name="uq_mpesa_b2b_request_key"),
        UniqueConstraint("company_id", "environment", "purpose", "source_reference", name="uq_mpesa_b2b_business_ref"),
        CheckConstraint("company_id <> master_id", name="ck_mpesa_b2b_distinct_merchants"),
        CheckConstraint("sender_shortcode <> recipient_shortcode AND length(sender_shortcode) BETWEEN 4 AND 12 AND length(recipient_shortcode) BETWEEN 4 AND 12", name="ck_mpesa_b2b_distinct_codes"),
        CheckConstraint("environment IN ('sandbox','production')", name="ck_mpesa_b2b_env"),
        CheckConstraint("direction IN ('company_to_master','master_to_company')", name="ck_mpesa_b2b_direction"),
        CheckConstraint("purpose IN ('commission_payment','funding_transfer') AND (purpose <> 'commission_payment' OR direction = 'company_to_master')", name="ck_mpesa_b2b_purpose"),
        CheckConstraint("currency = 'LSL' AND amount_minor BETWEEN 1 AND 100000000000", name="ck_mpesa_b2b_amount"),
        CheckConstraint("length(source_reference) > 0 AND length(idempotency_key) >= 8", name="ck_mpesa_b2b_reference"),
        CheckConstraint("status IN ('pending_review','approved_plan','rejected')", name="ck_mpesa_b2b_status"),
        CheckConstraint("(status = 'pending_review' AND reviewed_by IS NULL AND reviewed_at IS NULL AND review_reference IS NULL) OR (status IN ('approved_plan','rejected') AND reviewed_by IS NOT NULL AND reviewed_by <> requested_by AND reviewed_at IS NOT NULL AND review_reference IS NOT NULL)", name="ck_mpesa_b2b_two_person_review"),
    )
