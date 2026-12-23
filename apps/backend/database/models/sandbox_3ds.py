"""One claim per QA token revision. No payment ledger, token or authentication data."""
import sqlalchemy as sa
from database.base import Base


class Sandbox3DS(Base):
    __tablename__ = "ipay_sandbox_3ds"
    reference = sa.Column(sa.String(43), primary_key=True)
    trace = sa.Column(sa.String(43), nullable=False, unique=True)
    link_id = sa.Column(sa.ForeignKey("ipay_sandbox_cards.link_id"), nullable=False, index=True)
    revision = sa.Column(sa.String(36), nullable=False, unique=True)
    session_digest = sa.Column(sa.String(64), nullable=False)
    contract = sa.Column(sa.String(64), nullable=False)
    started = sa.Column(sa.BigInteger, nullable=False)
    finished = sa.Column(sa.BigInteger)
    state = sa.Column(sa.String(24), nullable=False)
    http_status = sa.Column(sa.Integer)
    code = sa.Column(sa.String(4))
    __table_args__ = (
        sa.CheckConstraint("state IN ('issued','not_authenticated','submitting','approved',"
                           "'review','unknown','cancelled')", name="ck_ipay_3ds_state"),
    )
