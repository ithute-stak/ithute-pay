"""Isolated synthetic refund accounting. Never represents a captured real payment."""
from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from database.base import Base, TimestampMixin, uuid_str


class CardRefundOriginal(Base, TimestampMixin):
    __tablename__="card_refund_originals"
    id: Mapped[str]=mapped_column(String(36),primary_key=True,default=uuid_str)
    application_id: Mapped[str]=mapped_column(ForeignKey("applications.id",ondelete="RESTRICT"),nullable=False)
    reference: Mapped[str]=mapped_column(String(64),nullable=False)
    amount_minor: Mapped[int]=mapped_column(BigInteger,nullable=False)
    reserved_minor: Mapped[int]=mapped_column(BigInteger,nullable=False,default=0)
    currency: Mapped[str]=mapped_column(String(3),nullable=False,default="LSL")
    source: Mapped[str]=mapped_column(String(24),nullable=False,default="offline_fixture")
    __table_args__=(
        UniqueConstraint("application_id","reference",name="uq_refund_original_reference"),
        CheckConstraint("amount_minor BETWEEN 1 AND 9999999999 AND reserved_minor BETWEEN 0 AND amount_minor AND currency = 'LSL'",name="ck_refund_original_balance"),
        CheckConstraint("source = 'offline_fixture'",name="ck_refund_original_source"),
    )


class CardRefundDraft(Base, TimestampMixin):
    __tablename__="card_refund_drafts"
    id: Mapped[str]=mapped_column(String(36),primary_key=True,default=uuid_str)
    original_id: Mapped[str]=mapped_column(ForeignKey("card_refund_originals.id",ondelete="RESTRICT"),nullable=False)
    idempotency_key: Mapped[str]=mapped_column(String(64),nullable=False)
    amount_minor: Mapped[int]=mapped_column(BigInteger,nullable=False)
    state: Mapped[str]=mapped_column(String(16),nullable=False,default="blocked")
    version: Mapped[int]=mapped_column(Integer,nullable=False,default=0)
    __table_args__=(
        UniqueConstraint("original_id","idempotency_key",name="uq_card_refund_key"),
        CheckConstraint("amount_minor BETWEEN 1 AND 9999999999 AND version >= 0",name="ck_card_refund_terms"),
        CheckConstraint("state IN ('blocked','cancelled')",name="ck_card_refund_state"),
    )


class CardRefundFeeSnapshot(Base, TimestampMixin):
    __tablename__="card_refund_fee_snapshots"
    refund_id: Mapped[str]=mapped_column(ForeignKey("card_refund_drafts.id",ondelete="RESTRICT"),primary_key=True)
    principal_minor: Mapped[int]=mapped_column(BigInteger,nullable=False)
    provider_cost_minor: Mapped[int]=mapped_column(BigInteger,nullable=False)
    commission_minor: Mapped[int]=mapped_column(BigInteger,nullable=False)
    agreement_id: Mapped[str | None]=mapped_column(ForeignKey("iveri_agreements.id",ondelete="RESTRICT"),nullable=True)
    agreement_version: Mapped[int | None]=mapped_column(Integer,nullable=True)
    source: Mapped[str]=mapped_column(String(24),nullable=False,default="offline_fixture")
    __table_args__=(
        CheckConstraint("principal_minor BETWEEN 1 AND 9999999999 AND provider_cost_minor BETWEEN 0 AND 9999999999 AND commission_minor BETWEEN 0 AND 999999999999",name="ck_refund_fee_amounts"),
        CheckConstraint("(agreement_id IS NULL AND agreement_version IS NULL) OR (agreement_id IS NOT NULL AND agreement_version IS NOT NULL AND agreement_version > 0)",name="ck_refund_fee_agreement"),
        CheckConstraint("source = 'offline_fixture'",name="ck_refund_fee_source"),
    )
