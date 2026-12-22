"""One durable claim per signed enrollment. No raw card columns."""
import sqlalchemy as sa
from database.base import Base


class IVeriCapture(Base):
    __tablename__ = "iveri_live_captures"
    id = sa.Column(sa.String(36), primary_key=True)
    merchant_id = sa.Column(sa.String(36), sa.ForeignKey("merchants.id"), nullable=False)
    application_id = sa.Column(sa.String(36), nullable=False)
    customer_id = sa.Column(sa.String(36), nullable=False)
    consent_id = sa.Column(sa.String(36), unique=True, nullable=False)
    statement = sa.Column(sa.LargeBinary, nullable=False)
    signature = sa.Column(sa.LargeBinary, nullable=False)
    signer_id = sa.Column(sa.String(64), nullable=False)
    key_id = sa.Column(sa.String(64), nullable=False)
    state = sa.Column(sa.String(16), nullable=False)
    request_id = sa.Column(sa.String(36), unique=True)
    ciphertext = sa.Column(sa.LargeBinary)
    __table_args__ = (
        sa.ForeignKeyConstraint(["customer_id", "application_id"],
                                ["payment_customers.id", "payment_customers.application_id"]),
        sa.CheckConstraint(
            "(state = 'quarantined' AND ciphertext IS NOT NULL AND request_id IS NOT NULL) OR "
            "(state IN ('claimed','review','revoked') AND ciphertext IS NULL)",
            name="ck_iveri_capture_state"),
    )


class IVeriCard(Base):
    """Customer-facing projection. The encrypted token stays on the original claim."""
    __tablename__ = "iveri_customer_cards"
    id = sa.Column(sa.String(36), sa.ForeignKey("iveri_live_captures.id"), primary_key=True)
    session_digest = sa.Column(sa.String(64), unique=True, nullable=False)
    approved_at = sa.Column(sa.BigInteger, nullable=False)
    consumed_at = sa.Column(sa.BigInteger)
    revoked_at = sa.Column(sa.BigInteger)
    last_four = sa.Column(sa.String(4))
    __table_args__ = (
        sa.CheckConstraint("last_four IS NULL OR (length(last_four) = 4 AND "
                           "consumed_at IS NOT NULL AND revoked_at IS NULL)",
                           name="ck_iveri_card_mask"),
    )
