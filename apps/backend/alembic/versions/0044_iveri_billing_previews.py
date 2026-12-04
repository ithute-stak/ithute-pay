"""Non-billable monthly statement previews."""
from alembic import op
import sqlalchemy as sa

revision="0044_iveri_billing_previews"
down_revision="0043_installment_fee_snapshots"
branch_labels=None
depends_on=None
TABLE="iveri_billing_previews"
CHECKS={
    "ck_iveri_billing_terms":"ends_on >= starts_on AND quoted_count BETWEEN 0 AND 10000 AND quoted_commission_minor >= 0",
    "ck_iveri_billing_blocked":"state = 'preview' AND billable_minor = 0"}
def upgrade():
    if not sa.inspect(op.get_bind()).has_table(TABLE):
        op.create_table(TABLE,
            sa.Column("id",sa.String(36),primary_key=True),
            sa.Column("application_id",sa.String(36),sa.ForeignKey("applications.id",ondelete="RESTRICT"),nullable=False),
            sa.Column("starts_on",sa.Date(),nullable=False),
            sa.Column("ends_on",sa.Date(),nullable=False),
            sa.Column("evidence_sha256",sa.String(64),nullable=False),
            sa.Column("snapshot_json",sa.Text(),nullable=False),
            sa.Column("quoted_count",sa.Integer(),nullable=False),
            sa.Column("quoted_commission_minor",sa.BigInteger(),nullable=False),
            sa.Column("billable_minor",sa.BigInteger(),nullable=False),
            sa.Column("state",sa.String(16),nullable=False),
            sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
            sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
            sa.UniqueConstraint("application_id","starts_on",name="uq_iveri_billing_month"),
            *(sa.CheckConstraint(v,name=k) for k,v in CHECKS.items()))
    i=sa.inspect(op.get_bind())
    columns={x["name"]:x for x in i.get_columns(TABLE)}
    if (set(columns)!={"id","application_id","starts_on","ends_on","evidence_sha256","snapshot_json","quoted_count","quoted_commission_minor","billable_minor","state","created_at","updated_at"}
            or any(x["nullable"] for x in columns.values())
            or i.get_pk_constraint(TABLE)["constrained_columns"]!=["id"]
            or not set(CHECKS)<={x["name"] for x in i.get_check_constraints(TABLE)}
            or not any(x["column_names"]==["application_id","starts_on"] for x in i.get_unique_constraints(TABLE))
            or not any(x["constrained_columns"]==["application_id"] and x["referred_table"]=="applications" and x["referred_columns"]==["id"] for x in i.get_foreign_keys(TABLE))):
        raise RuntimeError("Incompatible billing preview schema")

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM "+TABLE)):
        raise RuntimeError("Refusing to erase billing preview history")
    op.drop_table(TABLE)
