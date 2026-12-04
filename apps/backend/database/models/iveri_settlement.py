"""Historical offline settlement discrepancy cases; never payment authority."""
from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from datetime import datetime
from database.base import Base, TimestampMixin, uuid_str


class IVeriSettlementCase(Base, TimestampMixin):
    __tablename__="iveri_settlement_cases"
    id: Mapped[str]=mapped_column(String(36),primary_key=True,default=uuid_str)
    application_id: Mapped[str]=mapped_column(ForeignKey("applications.id",ondelete="RESTRICT"),nullable=False)
    evidence_sha256: Mapped[str]=mapped_column(String(64),nullable=False)
    acquirer: Mapped[str]=mapped_column(String(32),nullable=False)
    merchant_usn: Mapped[str]=mapped_column(String(20),nullable=False)
    cycle: Mapped[str]=mapped_column(String(8),nullable=False)
    expected_minor: Mapped[int]=mapped_column(BigInteger,nullable=False)
    reported_minor: Mapped[int]=mapped_column(BigInteger,nullable=False)
    bank_minor: Mapped[int]=mapped_column(BigInteger,nullable=False)
    discrepancies: Mapped[int]=mapped_column(Integer,nullable=False)
    reasons: Mapped[str]=mapped_column(String(160),nullable=False)
    submitted_by: Mapped[str]=mapped_column(String(36),nullable=False)
    reviewed_by: Mapped[str | None]=mapped_column(String(36),nullable=True)
    reviewed_at: Mapped[datetime | None]=mapped_column(DateTime(timezone=True),nullable=True)
    state: Mapped[str]=mapped_column(String(16),nullable=False,default="open")
    version: Mapped[int]=mapped_column(Integer,nullable=False,default=0)
    __table_args__=(
        UniqueConstraint("application_id","evidence_sha256",name="uq_iveri_settlement_evidence"),
        CheckConstraint("expected_minor >= 0 AND reported_minor >= 0 AND bank_minor >= 0 AND discrepancies >= 0",name="ck_iveri_settlement_amounts"),
        CheckConstraint("(state = 'open' AND version = 0 AND reviewed_by IS NULL AND reviewed_at IS NULL) OR (state IN ('reviewed','rejected') AND version = 1 AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL AND reviewed_by <> submitted_by)",name="ck_iveri_settlement_review"),
    )
