"""Frozen recurring and batch quotes."""
from alembic import op
import sqlalchemy as sa

revision="0043_installment_fee_snapshots"
down_revision="0042_iveri_settlement_cases"
branch_labels=None
depends_on=None
TABLE="card_installment_fee_snapshots"
CHECKS={
    "ck_installment_fee_amounts":"principal_minor BETWEEN 1 AND 9999999999 AND provider_cost_minor >= 0 AND commission_minor >= 0 AND provider_cost_minor + commission_minor <= principal_minor",
    "ck_installment_fee_operation":"(operation = 'recurring' AND batch_item_id IS NULL) OR (operation = 'batch' AND batch_item_id IS NOT NULL)",
    "ck_installment_fee_agreement":"(agreement_id IS NULL AND agreement_version IS NULL) OR (agreement_id IS NOT NULL AND agreement_version > 0 AND agreement_version IS NOT NULL)",
    "ck_installment_fee_source":"source = 'offline_fixture'"}
FKS={"installment_id":"card_installments","draft_id":"collection_drafts","batch_item_id":"card_batch_items","agreement_id":"iveri_agreements"}
NULLABLE={"batch_item_id","agreement_id","agreement_version"}
AMOUNTS=("principal_minor","provider_cost_minor","commission_minor")

def upgrade():
    if not sa.inspect(op.get_bind()).has_table(TABLE):
        op.create_table(TABLE,
            *(sa.Column(k,sa.String(36),sa.ForeignKey(v+".id",ondelete="RESTRICT"),primary_key=k=="installment_id",nullable=k in NULLABLE) for k,v in FKS.items()),
            *(sa.Column(k,sa.BigInteger(),nullable=False) for k in AMOUNTS),
            sa.Column("operation",sa.String(16),nullable=False),
            sa.Column("rate",sa.String(80),nullable=False),
            sa.Column("agreement_version",sa.Integer(),nullable=True),
            sa.Column("source",sa.String(24),nullable=False),
            sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
            sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
            sa.UniqueConstraint("draft_id"),sa.UniqueConstraint("batch_item_id"),
            *(sa.CheckConstraint(v,name=k) for k,v in CHECKS.items()))
    i=sa.inspect(op.get_bind())
    c={x["name"]:x for x in i.get_columns(TABLE)}
    if (set(c)!=set(FKS)|set(AMOUNTS)|{"operation","rate","agreement_version","source","created_at","updated_at"}
            or any(x["nullable"]!=(k in NULLABLE) for k,x in c.items())
            or i.get_pk_constraint(TABLE)["constrained_columns"]!=["installment_id"]
            or not set(CHECKS)<={x["name"] for x in i.get_check_constraints(TABLE)}
            or not all(any(x["column_names"]==[k] for x in i.get_unique_constraints(TABLE)) for k in ("draft_id","batch_item_id"))
            or not all(any(x["constrained_columns"]==[k] and x["referred_table"]==v and x["referred_columns"]==["id"] for x in i.get_foreign_keys(TABLE)) for k,v in FKS.items())):
        raise RuntimeError("Incompatible installment fee snapshot schema")

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM "+TABLE)):
        raise RuntimeError("Refusing to erase installment quotation history")
    op.drop_table(TABLE)
