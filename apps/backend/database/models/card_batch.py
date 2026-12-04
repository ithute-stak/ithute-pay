"""Offline batch tracking; no provider batch upload or settlement authority."""
from datetime import date
from sqlalchemy import BigInteger, CheckConstraint, Date, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from database.base import Base, TimestampMixin, uuid_str


class CardBatch(Base, TimestampMixin):
    __tablename__ = "card_batches"
    id: Mapped[str] = mapped_column(String(36),primary_key=True,default=uuid_str)
    application_id: Mapped[str] = mapped_column(ForeignKey("applications.id",ondelete="RESTRICT"),nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(64),nullable=False)
    due_on: Mapped[date] = mapped_column(Date,nullable=False)
    item_limit: Mapped[int] = mapped_column(Integer,nullable=False)
    __table_args__ = (
        UniqueConstraint("application_id","idempotency_key",name="uq_card_batch_key"),
        CheckConstraint("item_limit BETWEEN 1 AND 200",name="ck_card_batch_limit"),
    )


class CardBatchItem(Base, TimestampMixin):
    __tablename__ = "card_batch_items"
    id: Mapped[str] = mapped_column(String(36),primary_key=True,default=uuid_str)
    batch_id: Mapped[str] = mapped_column(ForeignKey("card_batches.id",ondelete="RESTRICT"),nullable=False)
    installment_id: Mapped[str] = mapped_column(ForeignKey("card_installments.id",ondelete="RESTRICT"),nullable=False)
    draft_id: Mapped[str | None] = mapped_column(ForeignKey("collection_drafts.id",ondelete="RESTRICT"),nullable=True,unique=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger,nullable=False)
    outcome: Mapped[str] = mapped_column(String(16),nullable=False)
    __table_args__ = (
        UniqueConstraint("batch_id","installment_id",name="uq_card_batch_item"),
        CheckConstraint("amount_minor BETWEEN 1 AND 9999999999",name="ck_card_batch_item_amount"),
        CheckConstraint("(outcome = 'reserved' AND draft_id IS NOT NULL) OR (outcome = 'blocked' AND draft_id IS NULL)",name="ck_card_batch_item_outcome"),
    )
