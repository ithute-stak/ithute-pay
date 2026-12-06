"""Synthetic commission rehearsal only; never a merchant receivable."""
from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, ForeignKeyConstraint, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from database.base import Base, TimestampMixin, uuid_str


class IVeriSyntheticInvoice(Base, TimestampMixin):
    __tablename__ = "iveri_synthetic_invoices"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    application_id: Mapped[str] = mapped_column(ForeignKey("applications.id", ondelete="RESTRICT"), nullable=False)
    reference: Mapped[str] = mapped_column(String(36), nullable=False)
    total_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    paid_minor: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    billable_minor: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="LSL")
    __table_args__ = (
        UniqueConstraint("application_id", "reference", name="uq_iveri_synthetic_invoice_ref"),
        UniqueConstraint("application_id", "id", name="uq_iveri_synthetic_invoice_scope"),
        CheckConstraint("total_minor BETWEEN 1 AND 999999999999 AND paid_minor BETWEEN 0 AND total_minor", name="ck_iveri_synthetic_invoice_amount"),
        CheckConstraint("billable_minor = 0 AND currency = 'LSL'", name="ck_iveri_synthetic_invoice_offline"),
    )


class IVeriSyntheticInvoicePayment(Base, TimestampMixin):
    __tablename__ = "iveri_synthetic_invoice_payments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    application_id: Mapped[str] = mapped_column(String(36), nullable=False)
    invoice_id: Mapped[str] = mapped_column(String(36), nullable=False)
    reference: Mapped[str] = mapped_column(String(36), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["application_id", "invoice_id"], ["iveri_synthetic_invoices.application_id", "iveri_synthetic_invoices.id"], ondelete="RESTRICT", name="fk_iveri_synthetic_payment_scope"),
        UniqueConstraint("application_id", "reference", name="uq_iveri_synthetic_payment_ref"),
        CheckConstraint("amount_minor BETWEEN 1 AND 999999999999", name="ck_iveri_synthetic_payment_amount"),
    )
