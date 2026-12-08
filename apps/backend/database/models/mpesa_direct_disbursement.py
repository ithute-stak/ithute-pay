"""Non-executing direct B2C loan disbursement plans and review records."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from database.base import Base, TimestampMixin, uuid_str


class MpesaDirectDisbursementPlan(Base, TimestampMixin):
    __tablename__ = "mpesa_direct_disbursement_plans"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    company_id: Mapped[str] = mapped_column(ForeignKey("merchants.id", ondelete="RESTRICT"), nullable=False)
    application_id: Mapped[str] = mapped_column(ForeignKey("applications.id", ondelete="RESTRICT"), nullable=False)
    master_id: Mapped[str] = mapped_column(ForeignKey("merchants.id", ondelete="RESTRICT"), nullable=False)
    environment: Mapped[str] = mapped_column(String(20), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="LSL")
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_reference: Mapped[str] = mapped_column(String(100), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(80), nullable=False)
    sender_shortcode: Mapped[str] = mapped_column(String(12), nullable=False)
    beneficiary_reference: Mapped[str] = mapped_column(String(100), nullable=False)
    request_snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    review_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending_review")
    requested_by: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    review_reference: Mapped[str | None] = mapped_column(String(100), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("company_id", "application_id", "idempotency_key", name="uq_mpesa_b2c_plan_request_key"),
        UniqueConstraint("company_id", "environment", "source_reference", name="uq_mpesa_b2c_plan_business_ref"),
        CheckConstraint("company_id <> master_id", name="ck_mpesa_b2c_plan_distinct_merchants"),
        CheckConstraint("length(sender_shortcode) BETWEEN 4 AND 12 AND length(beneficiary_reference) BETWEEN 1 AND 100", name="ck_mpesa_b2c_plan_distinct_codes"),
        CheckConstraint("environment IN ('sandbox','production')", name="ck_mpesa_b2c_plan_env"),
        CheckConstraint("currency = 'LSL' AND amount_minor BETWEEN 1 AND 100000000000", name="ck_mpesa_b2c_plan_amount"),
        CheckConstraint("length(source_reference) > 0 AND length(idempotency_key) >= 8", name="ck_mpesa_b2c_plan_reference"),
        CheckConstraint("status IN ('pending_review','approved_plan','rejected')", name="ck_mpesa_b2c_plan_status"),
        CheckConstraint("(status = 'pending_review' AND reviewed_by IS NULL AND reviewed_at IS NULL AND review_reference IS NULL) OR (status IN ('approved_plan','rejected') AND reviewed_by IS NOT NULL AND reviewed_by <> requested_by AND reviewed_at IS NOT NULL AND review_reference IS NOT NULL)", name="ck_mpesa_b2c_plan_two_person_review"),
    )
