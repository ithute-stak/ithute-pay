"""Unified collection rehearsal identity; not a provider transaction."""
from datetime import date
from sqlalchemy import BigInteger, CheckConstraint, Date, ForeignKey, ForeignKeyConstraint, Integer, String, UniqueConstraint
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


class LoanRepaymentHoldEvent(Base, TimestampMixin):
    """Append-only offline review/cancellation history; never settlement evidence."""
    __tablename__="loan_repayment_hold_events"
    id: Mapped[str]=mapped_column(String(36),primary_key=True,default=uuid_str)
    hold_id: Mapped[str]=mapped_column(ForeignKey("loan_repayment_holds.id",ondelete="RESTRICT"),nullable=False)
    sequence: Mapped[int]=mapped_column(Integer,nullable=False)
    event: Mapped[str]=mapped_column(String(24),nullable=False)
    reason: Mapped[str]=mapped_column(String(32),nullable=False)
    __table_args__=(
        UniqueConstraint("hold_id","sequence",name="uq_loan_hold_event_sequence"),
        UniqueConstraint("hold_id","event",name="uq_loan_hold_event_type"),
        CheckConstraint("sequence BETWEEN 1 AND 2",name="ck_loan_hold_event_sequence"),
        CheckConstraint("(event = 'review_required' AND sequence = 1 AND reason IN ('unknown_outcome','conflicting_evidence')) OR (event = 'cancelled_offline' AND reason = 'operator_cancelled')",name="ck_loan_hold_event_type"),
    )


class LenderRepaymentSnapshot(Base, TimestampMixin):
    """Immutable, application-attested test obligations; not certified debt or consent."""
    __tablename__="lender_repayment_snapshots"
    id: Mapped[str]=mapped_column(String(36),primary_key=True,default=uuid_str)
    application_id: Mapped[str]=mapped_column(ForeignKey("applications.id",ondelete="RESTRICT"),nullable=False)
    customer_id: Mapped[str]=mapped_column(String(36),nullable=False)
    submitted_by_key_id: Mapped[str]=mapped_column(ForeignKey("api_keys.id",ondelete="RESTRICT"),nullable=False)
    loan_reference: Mapped[str]=mapped_column(String(36),nullable=False)
    installment_reference: Mapped[str]=mapped_column(String(36),nullable=False)
    version: Mapped[int]=mapped_column(Integer,nullable=False)
    as_of: Mapped[date]=mapped_column(Date,nullable=False)
    due_on: Mapped[date]=mapped_column(Date,nullable=False)
    outstanding_minor: Mapped[int]=mapped_column(BigInteger,nullable=False)
    installment_remaining_minor: Mapped[int]=mapped_column(BigInteger,nullable=False)
    currency: Mapped[str]=mapped_column(String(3),nullable=False)
    fingerprint: Mapped[str]=mapped_column(String(64),nullable=False)
    __table_args__=(
        ForeignKeyConstraint(["customer_id","application_id"],["payment_customers.id","payment_customers.application_id"],ondelete="RESTRICT",name="fk_lender_snapshot_customer_scope"),
        UniqueConstraint("application_id","loan_reference","version",name="uq_lender_snapshot_revision"),
        CheckConstraint("version BETWEEN 1 AND 2147483647 AND outstanding_minor BETWEEN 0 AND 9999999999 AND installment_remaining_minor BETWEEN 0 AND outstanding_minor AND currency = 'LSL'",name="ck_lender_snapshot_terms"),
    )
