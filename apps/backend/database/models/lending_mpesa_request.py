"""Durable offline lending requests, never a checkout session or payout."""
from datetime import datetime

from sqlalchemy import (
    BigInteger, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint,
    Index, Integer, JSON, String, UniqueConstraint, text,
)
from sqlalchemy.orm import Mapped, mapped_column

from database.base import Base, TimestampMixin, uuid_str


class LendingMpesaRequest(Base, TimestampMixin):
    __tablename__ = "lending_mpesa_requests"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    binding_id: Mapped[str] = mapped_column(ForeignKey("lending_company_bindings.id", ondelete="RESTRICT"), nullable=False)
    merchant_id: Mapped[str] = mapped_column(ForeignKey("merchants.id", ondelete="RESTRICT"), nullable=False)
    application_id: Mapped[str] = mapped_column(ForeignKey("applications.id", ondelete="RESTRICT"), nullable=False)
    customer_id: Mapped[str] = mapped_column(String(36), nullable=False)
    submitted_by_key_id: Mapped[str] = mapped_column(ForeignKey("api_keys.id", ondelete="RESTRICT"), nullable=False)
    cancelled_by_key_id: Mapped[str | None] = mapped_column(ForeignKey("api_keys.id", ondelete="RESTRICT"), nullable=True)
    environment: Mapped[str] = mapped_column(String(10), nullable=False, default="test")
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    purpose: Mapped[str] = mapped_column(String(24), nullable=False)
    loan_reference: Mapped[str] = mapped_column(String(36), nullable=False)
    reference: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(80), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="LSL")
    # Only validated opaque identifiers and amounts, no credentials or PII.
    terms: Mapped[dict] = mapped_column(JSON, nullable=False)
    preflight_snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="prepared")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        ForeignKeyConstraint(["customer_id", "application_id"], ["payment_customers.id", "payment_customers.application_id"],
                             name="fk_lending_request_customer_scope", ondelete="RESTRICT"),
        UniqueConstraint("application_id", "idempotency_key", name="uq_lending_request_key"),
        UniqueConstraint("merchant_id", "reference", name="uq_lending_request_reference"),
        # Cancellation releases only the active-loan rehearsal guard; the
        # original reference and idempotency key are permanently retained.
        Index("uq_lending_open_loan", "merchant_id", "loan_reference", unique=True,
              postgresql_where=text("status = 'prepared'"), sqlite_where=text("status = 'prepared'")),
        Index("ix_lending_request_scope", "binding_id", "application_id", "id"),
        CheckConstraint("environment = 'test' AND currency = 'LSL' AND amount_minor BETWEEN 1 AND 9999999999",
                        name="ck_lending_request_test_amount"),
        CheckConstraint("(kind = 'disbursement' AND purpose IN ('new_loan','top_up_cash')) OR "
                        "(kind = 'checkout' AND purpose IN ('installment','partial_repayment','early_settlement'))",
                        name="ck_lending_request_kind"),
        CheckConstraint("length(reference) BETWEEN 1 AND 64 AND length(idempotency_key) BETWEEN 8 AND 80 "
                        "AND length(request_fingerprint) = 64", name="ck_lending_request_identifiers"),
        CheckConstraint("(status = 'prepared' AND version = 0 AND cancelled_by_key_id IS NULL AND cancelled_at IS NULL) OR "
                        "(status = 'cancelled' AND version = 1 AND cancelled_by_key_id IS NOT NULL AND cancelled_at IS NOT NULL)",
                        name="ck_lending_request_lifecycle"),
    )
