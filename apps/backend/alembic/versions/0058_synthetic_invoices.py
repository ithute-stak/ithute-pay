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


def create_tables():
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


def upgrade():
    inspector = sa.inspect(op.get_bind())
    names = ("iveri_synthetic_invoices", "iveri_synthetic_invoice_payments")
    present = [inspector.has_table(name) for name in names]
    if not any(present):
        create_tables()
    elif not all(present):
        raise RuntimeError("Incomplete synthetic invoice schema")
    from database.models.iveri_invoice_rehearsal import IVeriSyntheticInvoice, IVeriSyntheticInvoicePayment
    inspector = sa.inspect(op.get_bind())
    for model in (IVeriSyntheticInvoice, IVeriSyntheticInvoicePayment):
        table = model.__table__
        columns = {c["name"]: c for c in inspector.get_columns(table.name)}
        if set(columns) != set(table.columns.keys()):
            raise RuntimeError("Incompatible synthetic invoice columns")
        for col in table.columns:
            actual = columns[col.name]
            if actual["nullable"] != col.nullable or actual["type"].compile(dialect=op.get_bind().dialect) != col.type.compile(dialect=op.get_bind().dialect):
                raise RuntimeError("Incompatible synthetic invoice column: " + col.name)
        if inspector.get_pk_constraint(table.name)["constrained_columns"] != ["id"]:
            raise RuntimeError("Incompatible synthetic invoice primary key")
        for constraint in table.constraints:
            if isinstance(constraint, sa.UniqueConstraint):
                if not any(x["column_names"] == list(constraint.columns.keys()) for x in inspector.get_unique_constraints(table.name)):
                    raise RuntimeError("Missing synthetic invoice uniqueness")
            elif isinstance(constraint, sa.CheckConstraint):
                if not any(x["name"] == constraint.name for x in inspector.get_check_constraints(table.name)):
                    raise RuntimeError("Missing synthetic invoice check")
            elif isinstance(constraint, sa.ForeignKeyConstraint):
                if not any(x["constrained_columns"] == list(constraint.columns.keys())
                           and x["referred_table"] == constraint.referred_table.name
                           and x["referred_columns"] == [e.column.name for e in constraint.elements]
                           and x.get("options", {}).get("ondelete") == "RESTRICT"
                           for x in inspector.get_foreign_keys(table.name)):
                    raise RuntimeError("Missing synthetic invoice foreign key")


def downgrade():
    for table in ("iveri_synthetic_invoice_payments", "iveri_synthetic_invoices"):
        if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM " + table)):
            raise RuntimeError("Refusing to erase synthetic invoice history")
    op.drop_table("iveri_synthetic_invoice_payments")
    op.drop_table("iveri_synthetic_invoices")
