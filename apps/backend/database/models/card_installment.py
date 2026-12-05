"""Offline recurring installment reservations, not payment transactions."""
from datetime import date
from sqlalchemy import BigInteger, CheckConstraint, Date, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from database.base import Base, TimestampMixin, uuid_str


class CardInstallment(Base, TimestampMixin):
    __tablename__ = "card_installments"
    id: Mapped[str] = mapped_column(String(36),primary_key=True,default=uuid_str)
    consent_id: Mapped[str] = mapped_column(ForeignKey("card_consents.id",ondelete="RESTRICT"),nullable=False)
    draft_id: Mapped[str | None] = mapped_column(ForeignKey("collection_drafts.id",ondelete="RESTRICT"),nullable=True,unique=True)
    period: Mapped[str] = mapped_column(String(7),nullable=False)
    due_on: Mapped[date] = mapped_column(Date,nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger,nullable=False)
    consent_version: Mapped[int] = mapped_column(Integer,nullable=False)
    version: Mapped[int] = mapped_column(Integer,nullable=False,default=0)
    state: Mapped[str] = mapped_column(String(16),nullable=False,default="planned")
    __table_args__ = (
        UniqueConstraint("consent_id","period",name="uq_card_installment_period"),
        CheckConstraint("amount_minor BETWEEN 1 AND 9999999999 AND version >= 0 AND consent_version >= 0",name="ck_card_installment_terms"),
        CheckConstraint("(state = 'planned' AND draft_id IS NULL) OR (state = 'reserved' AND draft_id IS NOT NULL) OR state = 'cancelled' OR (state IN ('sandbox_planned','sandbox_held','sandbox_cancel') AND draft_id IS NULL)",name="ck_card_installment_state"),
    )


class CardInstallmentFeeSnapshot(Base, TimestampMixin):
    """One frozen quote per installment, whether reserved alone or in a batch."""
    __tablename__="card_installment_fee_snapshots"
    installment_id: Mapped[str]=mapped_column(ForeignKey("card_installments.id",ondelete="RESTRICT"),primary_key=True)
    draft_id: Mapped[str]=mapped_column(ForeignKey("collection_drafts.id",ondelete="RESTRICT"),nullable=False,unique=True)
    batch_item_id: Mapped[str | None]=mapped_column(ForeignKey("card_batch_items.id",ondelete="RESTRICT"),nullable=True,unique=True)
    operation: Mapped[str]=mapped_column(String(16),nullable=False)
    principal_minor: Mapped[int]=mapped_column(BigInteger,nullable=False)
    provider_cost_minor: Mapped[int]=mapped_column(BigInteger,nullable=False)
    commission_minor: Mapped[int]=mapped_column(BigInteger,nullable=False)
    rate: Mapped[str]=mapped_column(String(80),nullable=False)
    agreement_id: Mapped[str | None]=mapped_column(ForeignKey("iveri_agreements.id",ondelete="RESTRICT"),nullable=True)
    agreement_version: Mapped[int | None]=mapped_column(Integer,nullable=True)
    source: Mapped[str]=mapped_column(String(24),nullable=False,default="offline_fixture")
    __table_args__=(
        CheckConstraint("principal_minor BETWEEN 1 AND 9999999999 AND provider_cost_minor >= 0 AND commission_minor >= 0 AND provider_cost_minor + commission_minor <= principal_minor",name="ck_installment_fee_amounts"),
        CheckConstraint("(operation = 'recurring' AND batch_item_id IS NULL) OR (operation = 'batch' AND batch_item_id IS NOT NULL)",name="ck_installment_fee_operation"),
        CheckConstraint("(agreement_id IS NULL AND agreement_version IS NULL) OR (agreement_id IS NOT NULL AND agreement_version > 0 AND agreement_version IS NOT NULL)",name="ck_installment_fee_agreement"),
        CheckConstraint("source = 'offline_fixture'",name="ck_installment_fee_source"),
    )
