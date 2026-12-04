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
