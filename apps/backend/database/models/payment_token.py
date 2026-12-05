"""Isolated test token registry; no raw PAN or CVV fields."""
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from database.base import Base, TimestampMixin, uuid_str


class PaymentToken(Base, TimestampMixin):
    __tablename__ = "payment_tokens"
    id: Mapped[str] = mapped_column(String(36),primary_key=True,default=uuid_str)
    application_id: Mapped[str] = mapped_column(String(36),nullable=False)
    customer_id: Mapped[str] = mapped_column(String(36),nullable=False)
    public_token: Mapped[str] = mapped_column(String(68),nullable=False,unique=True)
    provider: Mapped[str] = mapped_column(String(16),nullable=False)
    credential_revision: Mapped[str] = mapped_column(String(64),nullable=False)
    provider_fingerprint: Mapped[str] = mapped_column(String(64),nullable=False)
    ciphertext: Mapped[str | None] = mapped_column(Text,nullable=True)
    state: Mapped[str] = mapped_column(String(16),nullable=False,default="fixture")
    version: Mapped[int] = mapped_column(Integer,nullable=False,default=0)
    __table_args__ = (
        ForeignKeyConstraint(["customer_id","application_id"],["payment_customers.id","payment_customers.application_id"],name="fk_payment_token_customer_scope",ondelete="RESTRICT"),
        UniqueConstraint("application_id","provider_fingerprint",name="uq_payment_token_provider_identity"),
        CheckConstraint("provider = 'iveri' AND version >= 0",name="ck_payment_token_provider"),
        CheckConstraint("(state IN ('fixture','sandbox_test') AND ciphertext IS NOT NULL) OR (state = 'revoked' AND ciphertext IS NULL)",name="ck_payment_token_state"),
    )
