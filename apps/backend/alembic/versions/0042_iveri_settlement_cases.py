"""Offline settlement cases."""
from alembic import op
import sqlalchemy as sa

revision="0042_iveri_settlement_cases"
down_revision="0041_pos_fee_snapshots"
branch_labels=None
depends_on=None
TABLE="iveri_settlement_cases"
CHECKS={
    "ck_iveri_settlement_amounts":"expected_minor >= 0 AND reported_minor >= 0 AND bank_minor >= 0 AND discrepancies >= 0",
    "ck_iveri_settlement_review":"(state = 'open' AND version = 0 AND reviewed_by IS NULL AND reviewed_at IS NULL) OR (state IN ('reviewed','rejected') AND version = 1 AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL AND reviewed_by <> submitted_by)"}
STRINGS={"evidence_sha256":64,"acquirer":32,"merchant_usn":20,"cycle":8,"reasons":160,"submitted_by":36,"state":16}
AMOUNTS=("expected_minor","reported_minor","bank_minor")

def upgrade():
    if not sa.inspect(op.get_bind()).has_table(TABLE):
        op.create_table(TABLE,
            sa.Column("id",sa.String(36),primary_key=True),
            sa.Column("application_id",sa.String(36),sa.ForeignKey("applications.id",ondelete="RESTRICT"),nullable=False),
            *(sa.Column(k,sa.String(v),nullable=False) for k,v in STRINGS.items()),
            *(sa.Column(k,sa.BigInteger(),nullable=False) for k in AMOUNTS),
            sa.Column("discrepancies",sa.Integer(),nullable=False),
            sa.Column("version",sa.Integer(),nullable=False),
            sa.Column("reviewed_by",sa.String(36),nullable=True),
            sa.Column("reviewed_at",sa.DateTime(timezone=True),nullable=True),
            sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
            sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
            sa.UniqueConstraint("application_id","evidence_sha256",name="uq_iveri_settlement_evidence"),
            *(sa.CheckConstraint(v,name=k) for k,v in CHECKS.items()))
    i=sa.inspect(op.get_bind())
    c={x["name"]:x for x in i.get_columns(TABLE)}
    if (set(c)!=set(STRINGS)|set(AMOUNTS)|{"id","application_id","discrepancies","version","reviewed_by","reviewed_at","created_at","updated_at"}
            or any(x["nullable"]!=(k in {"reviewed_by","reviewed_at"}) for k,x in c.items())
            or i.get_pk_constraint(TABLE)["constrained_columns"]!=["id"]
            or not set(CHECKS)<={x["name"] for x in i.get_check_constraints(TABLE)}
            or not any(x["column_names"]==["application_id","evidence_sha256"] for x in i.get_unique_constraints(TABLE))
            or not any(x["constrained_columns"]==["application_id"] and x["referred_table"]=="applications" and x["referred_columns"]==["id"] for x in i.get_foreign_keys(TABLE))):
        raise RuntimeError("Incompatible settlement case schema")

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM "+TABLE)):
        raise RuntimeError("Refusing to erase settlement review history")
    op.drop_table(TABLE)
