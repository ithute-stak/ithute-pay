"""No contact details, credentials, loan balances, card or provider tokens."""
import sqlalchemy as sa
from database.base import Base, TimestampMixin, uuid_str


class CustomerLink(Base, TimestampMixin):
    __tablename__ = "ipay_customer_links"
    id = sa.Column(sa.String(36), primary_key=True, default=uuid_str)
    merchant_id = sa.Column(sa.ForeignKey("merchants.id"), nullable=False)
    application_id = sa.Column(sa.String(36), nullable=False)
    customer_id = sa.Column(sa.String(36), nullable=False, unique=True)
    subject = sa.Column(sa.String(36), nullable=False)
    source = sa.Column(sa.String(16), nullable=False)
    company = sa.Column(sa.String(36), nullable=False)
    account = sa.Column(sa.String(36), nullable=False)
    borrower = sa.Column(sa.String(36), nullable=False)
    consent_version = sa.Column(sa.String(40), nullable=False)
    session_digest = sa.Column(sa.String(64), nullable=False)
    revoked_at = sa.Column(sa.DateTime(timezone=True))
    __table_args__ = (
        sa.ForeignKeyConstraint(["customer_id", "application_id"],
                                ["payment_customers.id", "payment_customers.application_id"]),
        sa.UniqueConstraint("application_id", "source", "company", "subject", name="uq_ipay_link_subject"),
        sa.UniqueConstraint("source", "company", "account", name="uq_ipay_link_account"),
        sa.UniqueConstraint("source", "company", "borrower", name="uq_ipay_link_borrower"),
        sa.CheckConstraint("source IN ('ipay','loanhub','batlokoa')", name="ck_ipay_link_source"),
    )
