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
        CheckConstraint("(state = 'planned' AND draft_id IS NULL) OR (state = 'reserved' AND draft_id IS NOT NULL) OR state = 'cancelled'",name="ck_card_installment_state"),
    )
