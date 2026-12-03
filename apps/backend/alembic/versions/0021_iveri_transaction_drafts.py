"""Add non-dispatchable iVeri transaction drafts.

Revision ID: 0021_iveri_transaction_drafts
Revises: 0020_mpesa_pt_monitor_history
"""
from alembic import op
import sqlalchemy as sa

revision = "0021_iveri_transaction_drafts"
down_revision = "0020_mpesa_pt_monitor_history"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("iveri_transaction_drafts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("application_id", sa.String(36), sa.ForeignKey("applications.id"), nullable=False),
        sa.Column("idempotency_key", sa.String(64), nullable=False),
        sa.Column("reference", sa.String(64), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("application_id", "idempotency_key", name="uq_iveri_draft_idempotency"),
        sa.UniqueConstraint("application_id", "reference", name="uq_iveri_draft_reference"),
        sa.CheckConstraint("amount_minor > 0 AND amount_minor <= 9999999999", name="ck_iveri_draft_amount"),
        sa.CheckConstraint("currency = 'LSL'", name="ck_iveri_draft_currency"),
        sa.CheckConstraint("state IN ('draft','review','cancelled')", name="ck_iveri_draft_state"),
        sa.CheckConstraint("version >= 0", name="ck_iveri_draft_version"))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM iveri_transaction_drafts")):
        raise RuntimeError("Refusing to erase existing card draft history")
    op.drop_table("iveri_transaction_drafts")
