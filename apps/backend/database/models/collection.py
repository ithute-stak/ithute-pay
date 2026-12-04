"""Unified collection rehearsal identity; not a provider transaction."""
from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from database.base import Base, TimestampMixin, uuid_str


class CollectionDraft(Base, TimestampMixin):
    __tablename__ = "collection_drafts"
    id: Mapped[str] = mapped_column(String(36),primary_key=True,default=uuid_str)
    application_id: Mapped[str] = mapped_column(ForeignKey("applications.id"),nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(64),nullable=False)
    reference: Mapped[str] = mapped_column(String(64),nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64),nullable=False)
    provider: Mapped[str] = mapped_column(String(16),nullable=False)
    payment_method: Mapped[str] = mapped_column(String(16),nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger,nullable=False)
    currency: Mapped[str] = mapped_column(String(3),nullable=False)
    state: Mapped[str] = mapped_column(String(16),nullable=False,default="draft")
    version: Mapped[int] = mapped_column(Integer,nullable=False,default=0)
    __table_args__ = (
        UniqueConstraint("application_id","idempotency_key",name="uq_collection_draft_key"),
        UniqueConstraint("application_id","reference",name="uq_collection_draft_reference"),
        CheckConstraint("(provider = 'mpesa' AND payment_method = 'mobile_money') OR (provider = 'iveri' AND payment_method = 'card')",name="ck_collection_draft_instrument"),
        CheckConstraint("amount_minor BETWEEN 1 AND 9999999999 AND currency = 'LSL'",name="ck_collection_draft_amount"),
        CheckConstraint("state IN ('draft','cancelled') AND version >= 0",name="ck_collection_draft_state"),
    )


class CollectionTokenBinding(Base, TimestampMixin):
    __tablename__ = "collection_token_bindings"
    draft_id: Mapped[str] = mapped_column(ForeignKey("collection_drafts.id",ondelete="RESTRICT"),primary_key=True)
    token_id: Mapped[str] = mapped_column(ForeignKey("payment_tokens.id",ondelete="RESTRICT"),nullable=False)
    credential_revision: Mapped[str] = mapped_column(String(64),nullable=False)
    token_version: Mapped[int] = mapped_column(Integer,nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64),nullable=False)
    __table_args__ = (
        CheckConstraint("token_version >= 0",name="ck_collection_binding_version"),
    )


class LoanRepaymentHold(Base, TimestampMixin):
    """One unresolved synthetic reservation per application/loan. No payment authority."""
    __tablename__="loan_repayment_holds"
    id: Mapped[str]=mapped_column(String(36),primary_key=True,default=uuid_str)
    application_id: Mapped[str]=mapped_column(ForeignKey("applications.id",ondelete="RESTRICT"),nullable=False)
    installment_id: Mapped[str]=mapped_column(ForeignKey("card_installments.id",ondelete="RESTRICT"),nullable=False,unique=True)
    draft_id: Mapped[str]=mapped_column(ForeignKey("collection_drafts.id",ondelete="RESTRICT"),nullable=False,unique=True)
    loan_reference: Mapped[str]=mapped_column(String(64),nullable=False)
    installment_reference: Mapped[str]=mapped_column(String(64),nullable=False)
    snapshot_version: Mapped[int]=mapped_column(Integer,nullable=False)
    snapshot_fingerprint: Mapped[str]=mapped_column(String(64),nullable=False)
    amount_minor: Mapped[int]=mapped_column(BigInteger,nullable=False)
    state: Mapped[str]=mapped_column(String(16),nullable=False,default="held")
    __table_args__=(
        UniqueConstraint("application_id","loan_reference",name="uq_loan_repayment_hold"),
        CheckConstraint("amount_minor BETWEEN 1 AND 9999999999 AND snapshot_version >= 0",name="ck_loan_hold_terms"),
        CheckConstraint("state = 'held'",name="ck_loan_hold_blocked"),
    )
