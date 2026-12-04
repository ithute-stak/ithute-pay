"""Offline POS identities; no PIN, PAN, track data or cryptographic device keys."""
from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from database.base import Base, TimestampMixin, uuid_str


class CardPOSTerminal(Base, TimestampMixin):
    __tablename__="card_pos_terminals"
    id: Mapped[str]=mapped_column(String(36),primary_key=True,default=uuid_str)
    application_id: Mapped[str]=mapped_column(ForeignKey("applications.id",ondelete="RESTRICT"),nullable=False)
    device_make: Mapped[str]=mapped_column(String(64),nullable=False)
    device_model: Mapped[str]=mapped_column(String(64),nullable=False)
    device_serial: Mapped[str]=mapped_column(String(64),nullable=False)
    terminal_code: Mapped[str]=mapped_column(String(8),nullable=False)
    credential_revision: Mapped[str]=mapped_column(String(64),nullable=False)
    state: Mapped[str]=mapped_column(String(16),nullable=False,default="fixture")
    version: Mapped[int]=mapped_column(Integer,nullable=False,default=0)
    __table_args__=(
        UniqueConstraint("device_make","device_serial",name="uq_card_pos_device"),
        UniqueConstraint("application_id","terminal_code",name="uq_card_pos_code"),
        CheckConstraint("state IN ('fixture','revoked') AND version >= 0",name="ck_card_pos_terminal_state"),
    )


class CardPOSSale(Base, TimestampMixin):
    __tablename__="card_pos_sales"
    id: Mapped[str]=mapped_column(String(36),primary_key=True,default=uuid_str)
    terminal_id: Mapped[str]=mapped_column(ForeignKey("card_pos_terminals.id",ondelete="RESTRICT"),nullable=False)
    idempotency_key: Mapped[str]=mapped_column(String(64),nullable=False)
    reference: Mapped[str]=mapped_column(String(64),nullable=False)
    amount_minor: Mapped[int]=mapped_column(BigInteger,nullable=False)
    terminal_version: Mapped[int]=mapped_column(Integer,nullable=False)
    credential_revision: Mapped[str]=mapped_column(String(64),nullable=False)
    currency: Mapped[str]=mapped_column(String(3),nullable=False,default="LSL")
    state: Mapped[str]=mapped_column(String(16),nullable=False,default="blocked")
    __table_args__=(
        UniqueConstraint("terminal_id","idempotency_key",name="uq_card_pos_sale_key"),
        UniqueConstraint("terminal_id","reference",name="uq_card_pos_sale_ref"),
        CheckConstraint("amount_minor BETWEEN 1 AND 9999999999 AND terminal_version >= 0 AND currency = 'LSL'",name="ck_card_pos_sale_terms"),
        CheckConstraint("state = 'blocked'",name="ck_card_pos_sale_state"),
    )


class CardPOSFeeSnapshot(Base, TimestampMixin):
    __tablename__="card_pos_fee_snapshots"
    sale_id: Mapped[str]=mapped_column(ForeignKey("card_pos_sales.id",ondelete="RESTRICT"),primary_key=True)
    principal_minor: Mapped[int]=mapped_column(BigInteger,nullable=False)
    provider_cost_minor: Mapped[int]=mapped_column(BigInteger,nullable=False)
    commission_minor: Mapped[int]=mapped_column(BigInteger,nullable=False)
    agreement_id: Mapped[str | None]=mapped_column(ForeignKey("iveri_agreements.id",ondelete="RESTRICT"),nullable=True)
    agreement_version: Mapped[int | None]=mapped_column(Integer,nullable=True)
    source: Mapped[str]=mapped_column(String(24),nullable=False,default="offline_fixture")
    __table_args__=(
        CheckConstraint("principal_minor BETWEEN 1 AND 9999999999 AND provider_cost_minor >= 0 AND commission_minor >= 0 AND provider_cost_minor + commission_minor <= principal_minor",name="ck_pos_fee_amounts"),
        CheckConstraint("(agreement_id IS NULL AND agreement_version IS NULL) OR (agreement_id IS NOT NULL AND agreement_version IS NOT NULL AND agreement_version > 0)",name="ck_pos_fee_agreement"),
        CheckConstraint("source = 'offline_fixture'",name="ck_pos_fee_source"),
    )
