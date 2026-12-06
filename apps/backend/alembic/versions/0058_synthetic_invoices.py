"""Create nonbillable synthetic invoice and payment tables."""
from alembic import op
import sqlalchemy as sa

revision = "0058_synthetic_invoices"
down_revision = "0057_sandbox_auth_evidence"
branch_labels = None
depends_on = None


def timestamps():
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def upgrade():
    op.create_table(
        "iveri_synthetic_invoices",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("application_id", sa.String(36), sa.ForeignKey("applications.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("reference", sa.String(36), nullable=False),
        sa.Column("total_minor", sa.BigInteger(), nullable=False),
        sa.Column("paid_minor", sa.BigInteger(), nullable=False),
        sa.Column("billable_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        *timestamps(),
        sa.UniqueConstraint("application_id", "reference", name="uq_iveri_synthetic_invoice_ref"),
        sa.UniqueConstraint("application_id", "id", name="uq_iveri_synthetic_invoice_scope"),
        sa.CheckConstraint("total_minor BETWEEN 1 AND 999999999999 AND paid_minor BETWEEN 0 AND total_minor", name="ck_iveri_synthetic_invoice_amount"),
        sa.CheckConstraint("billable_minor = 0 AND currency = 'LSL'", name="ck_iveri_synthetic_invoice_offline"),
    )
    op.create_table(
        "iveri_synthetic_invoice_payments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.Column("invoice_id", sa.String(36), nullable=False),
        sa.Column("reference", sa.String(36), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        *timestamps(),
        sa.ForeignKeyConstraint(["application_id", "invoice_id"], ["iveri_synthetic_invoices.application_id", "iveri_synthetic_invoices.id"], ondelete="RESTRICT", name="fk_iveri_synthetic_payment_scope"),
        sa.UniqueConstraint("application_id", "reference", name="uq_iveri_synthetic_payment_ref"),
        sa.CheckConstraint("amount_minor BETWEEN 1 AND 999999999999", name="ck_iveri_synthetic_payment_amount"),
    )


def downgrade():
    for table in ("iveri_synthetic_invoice_payments", "iveri_synthetic_invoices"):
        if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM " + table)):
            raise RuntimeError("Refusing to erase synthetic invoice history")
    op.drop_table("iveri_synthetic_invoice_payments")
    op.drop_table("iveri_synthetic_invoices")
