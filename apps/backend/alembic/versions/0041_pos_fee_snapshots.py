"""Non-posting POS quotations."""
from alembic import op
import sqlalchemy as sa

revision="0041_pos_fee_snapshots"
down_revision="0040_card_pos"
branch_labels=None
depends_on=None
TABLE="card_pos_fee_snapshots"
CHECKS={
    "ck_pos_fee_amounts":"principal_minor BETWEEN 1 AND 9999999999 AND provider_cost_minor >= 0 AND commission_minor >= 0 AND provider_cost_minor + commission_minor <= principal_minor",
    "ck_pos_fee_agreement":"(agreement_id IS NULL AND agreement_version IS NULL) OR (agreement_id IS NOT NULL AND agreement_version IS NOT NULL AND agreement_version > 0)",
    "ck_pos_fee_source":"source = 'offline_fixture'"}

def upgrade():
    i=sa.inspect(op.get_bind())
    if not i.has_table(TABLE):
        op.create_table(TABLE,
            sa.Column("sale_id",sa.String(36),sa.ForeignKey("card_pos_sales.id",ondelete="RESTRICT"),primary_key=True),
            *(sa.Column(k,sa.BigInteger(),nullable=False) for k in ("principal_minor","provider_cost_minor","commission_minor")),
            sa.Column("agreement_id",sa.String(36),sa.ForeignKey("iveri_agreements.id",ondelete="RESTRICT"),nullable=True),
            sa.Column("agreement_version",sa.Integer(),nullable=True),
            sa.Column("source",sa.String(24),nullable=False),
            sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
            sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
            *(sa.CheckConstraint(v,name=k) for k,v in CHECKS.items()))
    i=sa.inspect(op.get_bind())
    c={x["name"]:x for x in i.get_columns(TABLE)}
    if (set(c)!={"sale_id","principal_minor","provider_cost_minor","commission_minor","agreement_id","agreement_version","source","created_at","updated_at"}
            or any(x["nullable"]!=(k in {"agreement_id","agreement_version"}) for k,x in c.items())
            or i.get_pk_constraint(TABLE)["constrained_columns"]!=["sale_id"]
            or not set(CHECKS)<={x["name"] for x in i.get_check_constraints(TABLE)}
            or not all(any(x["constrained_columns"]==[k] and x["referred_table"]==v and x["referred_columns"]==["id"] for x in i.get_foreign_keys(TABLE)) for k,v in {"sale_id":"card_pos_sales","agreement_id":"iveri_agreements"}.items())):
        raise RuntimeError("Incompatible POS fee snapshot schema")

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM "+TABLE)):
        raise RuntimeError("Refusing to erase POS quotation history")
    op.drop_table(TABLE)
