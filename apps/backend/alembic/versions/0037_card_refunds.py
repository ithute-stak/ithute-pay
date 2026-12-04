"""Synthetic refund balance persistence."""
from alembic import op
import sqlalchemy as sa

revision="0037_card_refunds"
down_revision="0036_card_batches"
branch_labels=None
depends_on=None

def timestamps():
    return [sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
            sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False)]

def verify(table,columns,unique,fk,target,checks):
    i=sa.inspect(op.get_bind())
    c={x["name"]:x for x in i.get_columns(table)}
    if (set(c)!=set(columns)|{"created_at","updated_at"} or any(x["nullable"] for x in c.values())
            or i.get_pk_constraint(table)["constrained_columns"]!=["id"]
            or not any(x["column_names"]==unique for x in i.get_unique_constraints(table))
            or not any(x["constrained_columns"]==[fk] and x["referred_table"]==target and x["referred_columns"]==["id"] for x in i.get_foreign_keys(table))
            or not set(checks)<={x["name"] for x in i.get_check_constraints(table)}):
        raise RuntimeError("Incompatible refund fixture schema")

def upgrade():
    if not sa.inspect(op.get_bind()).has_table("card_refund_originals"):
        op.create_table("card_refund_originals",sa.Column("id",sa.String(36),primary_key=True),
            sa.Column("application_id",sa.String(36),sa.ForeignKey("applications.id",ondelete="RESTRICT"),nullable=False),
            sa.Column("reference",sa.String(64),nullable=False),
            sa.Column("amount_minor",sa.BigInteger(),nullable=False),
            sa.Column("reserved_minor",sa.BigInteger(),nullable=False),
            sa.Column("currency",sa.String(3),nullable=False),sa.Column("source",sa.String(24),nullable=False),
            *timestamps(),sa.UniqueConstraint("application_id","reference",name="uq_refund_original_reference"),
            sa.CheckConstraint("amount_minor BETWEEN 1 AND 9999999999 AND reserved_minor BETWEEN 0 AND amount_minor AND currency = 'LSL'",name="ck_refund_original_balance"),
            sa.CheckConstraint("source = 'offline_fixture'",name="ck_refund_original_source"))
    verify("card_refund_originals",["id","application_id","reference","amount_minor","reserved_minor","currency","source"],
        ["application_id","reference"],"application_id","applications",["ck_refund_original_balance","ck_refund_original_source"])
    if not sa.inspect(op.get_bind()).has_table("card_refund_drafts"):
        op.create_table("card_refund_drafts",sa.Column("id",sa.String(36),primary_key=True),
            sa.Column("original_id",sa.String(36),sa.ForeignKey("card_refund_originals.id",ondelete="RESTRICT"),nullable=False),
            sa.Column("idempotency_key",sa.String(64),nullable=False),sa.Column("amount_minor",sa.BigInteger(),nullable=False),
            sa.Column("state",sa.String(16),nullable=False),sa.Column("version",sa.Integer(),nullable=False),
            *timestamps(),sa.UniqueConstraint("original_id","idempotency_key",name="uq_card_refund_key"),
            sa.CheckConstraint("amount_minor BETWEEN 1 AND 9999999999 AND version >= 0",name="ck_card_refund_terms"),
            sa.CheckConstraint("state IN ('blocked','cancelled')",name="ck_card_refund_state"))
    verify("card_refund_drafts",["id","original_id","idempotency_key","amount_minor","state","version"],
        ["original_id","idempotency_key"],"original_id","card_refund_originals",["ck_card_refund_terms","ck_card_refund_state"])

def downgrade():
    for table in ("card_refund_drafts","card_refund_originals"):
        if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM "+table)):
            raise RuntimeError("Refusing to erase refund history")
    op.drop_table("card_refund_drafts")
    op.drop_table("card_refund_originals")
