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
