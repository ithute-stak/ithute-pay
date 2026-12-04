"""Opaque customer registry; no provider credentials or personal card data."""
from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from database.base import Base, TimestampMixin, uuid_str


class PaymentCustomer(Base, TimestampMixin):
    __tablename__ = "payment_customers"
    id: Mapped[str] = mapped_column(String(36),primary_key=True,default=uuid_str)
    application_id: Mapped[str] = mapped_column(ForeignKey("applications.id"),nullable=False)
    external_reference: Mapped[str] = mapped_column(String(64),nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(64),nullable=False)
    state: Mapped[str] = mapped_column(String(16),nullable=False,default="active")
    version: Mapped[int] = mapped_column(Integer,nullable=False,default=0)
    __table_args__ = (
        UniqueConstraint("application_id","external_reference",name="uq_payment_customer_reference"),
        UniqueConstraint("application_id","idempotency_key",name="uq_payment_customer_key"),
        UniqueConstraint("id","application_id",name="uq_payment_customer_scope"),
        CheckConstraint("state IN ('active','disabled') AND version >= 0",name="ck_payment_customer_state"),
    )
