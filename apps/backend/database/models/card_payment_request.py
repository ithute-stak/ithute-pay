"""Offline payment link request identity; not an issued checkout link."""
from datetime import date
from sqlalchemy import BigInteger, CheckConstraint, Date, ForeignKeyConstraint, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from database.base import Base, TimestampMixin, uuid_str


class CardPaymentRequest(Base, TimestampMixin):
    __tablename__="card_payment_requests"
    id: Mapped[str]=mapped_column(String(36),primary_key=True,default=uuid_str)
    application_id: Mapped[str]=mapped_column(String(36),nullable=False)
    customer_id: Mapped[str]=mapped_column(String(36),nullable=False)
    reference: Mapped[str]=mapped_column(String(64),nullable=False)
    idempotency_key: Mapped[str]=mapped_column(String(64),nullable=False)
    amount_minor: Mapped[int]=mapped_column(BigInteger,nullable=False)
    currency: Mapped[str]=mapped_column(String(3),nullable=False,default="LSL")
    expires_on: Mapped[date]=mapped_column(Date,nullable=False)
    credential_revision: Mapped[str]=mapped_column(String(64),nullable=False)
    state: Mapped[str]=mapped_column(String(16),nullable=False,default="draft")
    version: Mapped[int]=mapped_column(Integer,nullable=False,default=0)
    __table_args__=(
        ForeignKeyConstraint(["customer_id","application_id"],["payment_customers.id","payment_customers.application_id"],name="fk_card_request_customer_scope",ondelete="RESTRICT"),
        UniqueConstraint("application_id","reference",name="uq_card_request_reference"),
        UniqueConstraint("application_id","idempotency_key",name="uq_card_request_key"),
        CheckConstraint("amount_minor BETWEEN 1 AND 9999999999 AND currency = 'LSL'",name="ck_card_request_amount"),
        CheckConstraint("state IN ('draft','cancelled') AND version >= 0",name="ck_card_request_state"),
    )
