"""One isolated simulator slot per direct profile. Never a payment credential."""
import sqlalchemy as sa

from database.base import Base


class SandboxCard(Base):
    __tablename__ = "ipay_sandbox_cards"
    link_id = sa.Column(sa.ForeignKey("ipay_customer_links.id"), primary_key=True)
    revision = sa.Column(sa.String(36), nullable=False, unique=True)
    state = sa.Column(sa.String(12), nullable=False)
    binding = sa.Column(sa.String(64), nullable=False)
    consent_version = sa.Column(sa.String(32), nullable=False)
    consent_at = sa.Column(sa.BigInteger, nullable=False)
    removed_at = sa.Column(sa.BigInteger)
    sealed = sa.Column(sa.LargeBinary)
    __table_args__ = (
        sa.CheckConstraint(
            "(state = 'saved' AND sealed IS NOT NULL) OR "
            "(state IN ('pending','failed','removed') AND sealed IS NULL)",
            name="ck_sandbox_card_storage"),
        sa.CheckConstraint("(state = 'removed') = (removed_at IS NOT NULL)",
                           name="ck_sandbox_card_removal"),
    )
