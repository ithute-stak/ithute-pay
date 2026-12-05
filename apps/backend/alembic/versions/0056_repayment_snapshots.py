"""Persist application-attested test lender obligations without payment authority."""
from alembic import op
import sqlalchemy as sa

revision="0056_repayment_snapshots"
down_revision="0055_iveri_sandbox_installments"
branch_labels=None
depends_on=None
TABLE="lender_repayment_snapshots"


def upgrade():
    # The historical initial migration creates current ORM metadata on fresh
    # installs. Accept only the expected existing schema, not arbitrary tables.
    if not sa.inspect(op.get_bind()).has_table(TABLE):
        op.create_table(TABLE,
            sa.Column("id",sa.String(36),primary_key=True),
            sa.Column("application_id",sa.String(36),sa.ForeignKey("applications.id",ondelete="RESTRICT"),nullable=False),
            sa.Column("customer_id",sa.String(36),nullable=False),
            sa.Column("submitted_by_key_id",sa.String(36),sa.ForeignKey("api_keys.id",ondelete="RESTRICT"),nullable=False),
            sa.Column("loan_reference",sa.String(36),nullable=False),
            sa.Column("installment_reference",sa.String(36),nullable=False),
            sa.Column("version",sa.Integer(),nullable=False),
            sa.Column("as_of",sa.Date(),nullable=False),
            sa.Column("due_on",sa.Date(),nullable=False),
            sa.Column("outstanding_minor",sa.BigInteger(),nullable=False),
            sa.Column("installment_remaining_minor",sa.BigInteger(),nullable=False),
            sa.Column("currency",sa.String(3),nullable=False),
            sa.Column("fingerprint",sa.String(64),nullable=False),
            sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
            sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
            sa.ForeignKeyConstraint(["customer_id","application_id"],["payment_customers.id","payment_customers.application_id"],ondelete="RESTRICT",name="fk_lender_snapshot_customer_scope"),
            sa.UniqueConstraint("application_id","loan_reference","version",name="uq_lender_snapshot_revision"),
            sa.CheckConstraint("version BETWEEN 1 AND 2147483647 AND outstanding_minor BETWEEN 0 AND 9999999999 AND installment_remaining_minor BETWEEN 0 AND outstanding_minor AND currency = 'LSL'",name="ck_lender_snapshot_terms"),
        )
    i=sa.inspect(op.get_bind())
    cols={c["name"]:c for c in i.get_columns(TABLE)}
    foreign_keys={(tuple(f["constrained_columns"]),f["referred_table"],
        tuple(f["referred_columns"]),f.get("options",{}).get("ondelete")) for f in i.get_foreign_keys(TABLE)}
    expected_keys={
        (("application_id",),"applications",("id",),"RESTRICT"),
        (("submitted_by_key_id",),"api_keys",("id",),"RESTRICT"),
        (("customer_id","application_id"),"payment_customers",("id","application_id"),"RESTRICT"),
    }
    if (set(cols)!={"id","application_id","customer_id","submitted_by_key_id",
            "loan_reference","installment_reference","version","as_of","due_on",
            "outstanding_minor","installment_remaining_minor","currency","fingerprint","created_at","updated_at"}
            or any(c["nullable"] for c in cols.values())
            or i.get_pk_constraint(TABLE)["constrained_columns"]!=["id"]
            or ("application_id","loan_reference","version") not in {
                tuple(u["column_names"]) for u in i.get_unique_constraints(TABLE)}
            or "ck_lender_snapshot_terms" not in {k["name"] for k in i.get_check_constraints(TABLE)}
            or not expected_keys<=foreign_keys):
        raise RuntimeError("Incompatible lender repayment snapshot schema")



def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM lender_repayment_snapshots")):
        raise RuntimeError("Refusing to discard lender snapshot history")
    op.drop_table(TABLE)
