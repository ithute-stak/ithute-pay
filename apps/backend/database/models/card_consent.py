"""Synthetic consent records, not evidence of actual cardholder authorization."""
from datetime import date
from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from database.base import Base, TimestampMixin, uuid_str


class CardConsent(Base, TimestampMixin):
    __tablename__ = "card_consents"
    id: Mapped[str] = mapped_column(String(36),primary_key=True,default=uuid_str)
    token_id: Mapped[str] = mapped_column(ForeignKey("payment_tokens.id",ondelete="RESTRICT"),nullable=False)
    reference: Mapped[str] = mapped_column(String(64),nullable=False)
    evidence_sha256: Mapped[str] = mapped_column(String(64),nullable=False)
    credential_revision: Mapped[str] = mapped_column(String(64),nullable=False)
    token_version: Mapped[int] = mapped_column(Integer,nullable=False)
    maximum_minor: Mapped[int] = mapped_column(BigInteger,nullable=False)
    currency: Mapped[str] = mapped_column(String(3),nullable=False,default="LSL")
    starts_on: Mapped[date] = mapped_column(Date,nullable=False)
    ends_on: Mapped[date] = mapped_column(Date,nullable=False)
    frequency: Mapped[str] = mapped_column(String(16),nullable=False)
    state: Mapped[str] = mapped_column(String(16),nullable=False,default="fixture")
    version: Mapped[int] = mapped_column(Integer,nullable=False,default=0)
    __table_args__ = (
        UniqueConstraint("token_id","reference",name="uq_card_consent_reference"),
        CheckConstraint("maximum_minor BETWEEN 1 AND 9999999999 AND currency = 'LSL'",name="ck_card_consent_amount"),
        CheckConstraint("starts_on <= ends_on AND frequency IN ('once','monthly')",name="ck_card_consent_terms"),
        CheckConstraint("state IN ('fixture','sandbox_test','revoked') AND version >= 0 AND token_version >= 0",name="ck_card_consent_state"),
    )


class SandboxAuthorizationEvidence(Base, TimestampMixin):
    """Immutable synthetic terms bound to a single mandate revision, never actual consent."""
    __tablename__="sandbox_authorization_evidence"
    consent_id: Mapped[str]=mapped_column(ForeignKey("card_consents.id",ondelete="RESTRICT"),primary_key=True)
    mandate_version: Mapped[int]=mapped_column(Integer,nullable=False)
    profile_version: Mapped[int]=mapped_column(Integer,nullable=False)
    recorded_on: Mapped[date]=mapped_column(Date,nullable=False)
    partial_amount_allowed: Mapped[bool]=mapped_column(Boolean,nullable=False)
    terms_sha256: Mapped[str]=mapped_column(String(64),nullable=False,unique=True)
    __table_args__=(
        CheckConstraint("mandate_version >= 0 AND profile_version > 0",name="ck_sandbox_authorization_versions"),
    )
