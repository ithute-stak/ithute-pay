"""Frozen offline statement previews; never invoices or receivables."""
from datetime import date
from sqlalchemy import BigInteger, CheckConstraint, Date, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from database.base import Base, TimestampMixin, uuid_str


class IVeriBillingPreview(Base, TimestampMixin):
    __tablename__="iveri_billing_previews"
    id: Mapped[str]=mapped_column(String(36),primary_key=True,default=uuid_str)
    application_id: Mapped[str]=mapped_column(ForeignKey("applications.id",ondelete="RESTRICT"),nullable=False)
    starts_on: Mapped[date]=mapped_column(Date,nullable=False)
    ends_on: Mapped[date]=mapped_column(Date,nullable=False)
    evidence_sha256: Mapped[str]=mapped_column(String(64),nullable=False)
    snapshot_json: Mapped[str]=mapped_column(Text,nullable=False)
    quoted_count: Mapped[int]=mapped_column(Integer,nullable=False)
    quoted_commission_minor: Mapped[int]=mapped_column(BigInteger,nullable=False)
    billable_minor: Mapped[int]=mapped_column(BigInteger,nullable=False,default=0)
    state: Mapped[str]=mapped_column(String(16),nullable=False,default="preview")
    __table_args__=(
        UniqueConstraint("application_id","starts_on",name="uq_iveri_billing_month"),
        CheckConstraint("ends_on >= starts_on AND quoted_count BETWEEN 0 AND 10000 AND quoted_commission_minor >= 0",name="ck_iveri_billing_terms"),
        CheckConstraint("state = 'preview' AND billable_minor = 0",name="ck_iveri_billing_blocked"),
    )
