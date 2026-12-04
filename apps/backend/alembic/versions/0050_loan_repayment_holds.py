"""Durable unresolved loan repayment rehearsal holds."""
from alembic import op
import sqlalchemy as sa

revision="0050_loan_repayment_holds"
down_revision="0049_iveri_environment_profiles"
branch_labels=None
depends_on=None
TABLE="loan_repayment_holds"
TARGETS={"application_id":"applications","installment_id":"card_installments","draft_id":"collection_drafts"}

def upgrade():
    if not sa.inspect(op.get_bind()).has_table(TABLE):
        op.create_table(TABLE,
            sa.Column("id",sa.String(36),primary_key=True),
            sa.Column("application_id",sa.String(36),sa.ForeignKey("applications.id",ondelete="RESTRICT"),nullable=False),
            sa.Column("installment_id",sa.String(36),sa.ForeignKey("card_installments.id",ondelete="RESTRICT"),nullable=False,unique=True),
            sa.Column("draft_id",sa.String(36),sa.ForeignKey("collection_drafts.id",ondelete="RESTRICT"),nullable=False,unique=True),
            sa.Column("loan_reference",sa.String(64),nullable=False),
            sa.Column("installment_reference",sa.String(64),nullable=False),
            sa.Column("snapshot_version",sa.Integer(),nullable=False),
            sa.Column("snapshot_fingerprint",sa.String(64),nullable=False),
            sa.Column("amount_minor",sa.BigInteger(),nullable=False),
            sa.Column("state",sa.String(16),nullable=False),
            sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
            sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
            sa.UniqueConstraint("application_id","loan_reference",name="uq_loan_repayment_hold"),
            sa.CheckConstraint("amount_minor BETWEEN 1 AND 9999999999 AND snapshot_version >= 0",name="ck_loan_hold_terms"),
            sa.CheckConstraint("state = 'held'",name="ck_loan_hold_blocked"))
    i=sa.inspect(op.get_bind())
    cols={c["name"]:c for c in i.get_columns(TABLE)}
    uniques={tuple(c["column_names"]) for c in i.get_unique_constraints(TABLE)}
    if (set(cols)!={"id","application_id","installment_id","draft_id","loan_reference","installment_reference",
            "snapshot_version","snapshot_fingerprint","amount_minor","state","created_at","updated_at"}
            or any(c["nullable"] for c in cols.values())
            or i.get_pk_constraint(TABLE)["constrained_columns"]!=["id"]
            or not {("application_id","loan_reference"),("installment_id",),("draft_id",)}<=uniques
            or not {"ck_loan_hold_terms","ck_loan_hold_blocked"}<={x["name"] for x in i.get_check_constraints(TABLE)}
            or not all(any(x["constrained_columns"]==[k] and x["referred_table"]==v and x["referred_columns"]==["id"]
                for x in i.get_foreign_keys(TABLE)) for k,v in TARGETS.items())):
        raise RuntimeError("Incompatible loan repayment hold schema")

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM "+TABLE)):
        raise RuntimeError("Refusing to discard unresolved loan repayment holds")
    op.drop_table(TABLE)
