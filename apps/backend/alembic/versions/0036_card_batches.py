"""Offline batch preparation history."""
from alembic import op
import sqlalchemy as sa

revision="0036_card_batches"
down_revision="0035_card_installments"
branch_labels=None
depends_on=None

def _timestamps():
    return [sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
            sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False)]


def _verify(table,columns,nullable,uniques,fks,checks):
    i=sa.inspect(op.get_bind())
    c={x["name"]:x for x in i.get_columns(table)}
    if (set(c)!=set(columns)|{"created_at","updated_at"}
            or any(x["nullable"]!=(k in nullable) for k,x in c.items())
            or i.get_pk_constraint(table)["constrained_columns"]!=["id"]
            or not all(any(x["column_names"]==v for x in i.get_unique_constraints(table)) for v in uniques)
            or not all(any(x["constrained_columns"]==[k] and x["referred_table"]==v and x["referred_columns"]==["id"] for x in i.get_foreign_keys(table)) for k,v in fks.items())
            or not set(checks)<={x["name"] for x in i.get_check_constraints(table)}):
        raise RuntimeError("Incompatible existing batch schema")


def upgrade():
    if not sa.inspect(op.get_bind()).has_table("card_batches"):
        op.create_table("card_batches",sa.Column("id",sa.String(36),primary_key=True),
            sa.Column("application_id",sa.String(36),sa.ForeignKey("applications.id",ondelete="RESTRICT"),nullable=False),
            sa.Column("idempotency_key",sa.String(64),nullable=False),
            sa.Column("due_on",sa.Date(),nullable=False),sa.Column("item_limit",sa.Integer(),nullable=False),
            *_timestamps(),sa.UniqueConstraint("application_id","idempotency_key",name="uq_card_batch_key"),
            sa.CheckConstraint("item_limit BETWEEN 1 AND 200",name="ck_card_batch_limit"))
    _verify("card_batches",["id","application_id","idempotency_key","due_on","item_limit"],[],
            [["application_id","idempotency_key"]],{"application_id":"applications"},["ck_card_batch_limit"])
    if not sa.inspect(op.get_bind()).has_table("card_batch_items"):
        op.create_table("card_batch_items",sa.Column("id",sa.String(36),primary_key=True),
            sa.Column("batch_id",sa.String(36),sa.ForeignKey("card_batches.id",ondelete="RESTRICT"),nullable=False),
            sa.Column("installment_id",sa.String(36),sa.ForeignKey("card_installments.id",ondelete="RESTRICT"),nullable=False),
            sa.Column("draft_id",sa.String(36),sa.ForeignKey("collection_drafts.id",ondelete="RESTRICT"),nullable=True,unique=True),
            sa.Column("amount_minor",sa.BigInteger(),nullable=False),sa.Column("outcome",sa.String(16),nullable=False),
            *_timestamps(),sa.UniqueConstraint("batch_id","installment_id",name="uq_card_batch_item"),
            sa.CheckConstraint("amount_minor BETWEEN 1 AND 9999999999",name="ck_card_batch_item_amount"),
            sa.CheckConstraint("(outcome = 'reserved' AND draft_id IS NOT NULL) OR (outcome = 'blocked' AND draft_id IS NULL)",name="ck_card_batch_item_outcome"))
    _verify("card_batch_items",["id","batch_id","installment_id","draft_id","amount_minor","outcome"],["draft_id"],
            [["draft_id"],["batch_id","installment_id"]],
            {"batch_id":"card_batches","installment_id":"card_installments","draft_id":"collection_drafts"},
            ["ck_card_batch_item_amount","ck_card_batch_item_outcome"])


def downgrade():
    for table in ("card_batch_items","card_batches"):
        if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM "+table)):
            raise RuntimeError("Refusing to erase batch history")
    op.drop_table("card_batch_items")
    op.drop_table("card_batches")
