"""Offline card payment requests."""
from alembic import op
import sqlalchemy as sa

revision="0039_card_payment_requests"
down_revision="0038_refund_fee_snapshots"
branch_labels=None
depends_on=None
TABLE="card_payment_requests"
STRINGS={"id":36,"application_id":36,"customer_id":36,"reference":64,"idempotency_key":64,
         "currency":3,"credential_revision":64,"state":16}
CHECKS={"ck_card_request_amount":"amount_minor BETWEEN 1 AND 9999999999 AND currency = 'LSL'",
        "ck_card_request_state":"state IN ('draft','cancelled') AND version >= 0"}

def upgrade():
    if not sa.inspect(op.get_bind()).has_table(TABLE):
        op.create_table(TABLE,sa.Column("id",sa.String(36),primary_key=True),
            *(sa.Column(k,sa.String(v),nullable=False) for k,v in STRINGS.items() if k!="id"),
            sa.Column("amount_minor",sa.BigInteger(),nullable=False),sa.Column("expires_on",sa.Date(),nullable=False),
            sa.Column("version",sa.Integer(),nullable=False),
            sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
            sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
            sa.ForeignKeyConstraint(["customer_id","application_id"],["payment_customers.id","payment_customers.application_id"],name="fk_card_request_customer_scope",ondelete="RESTRICT"),
            sa.UniqueConstraint("application_id","reference",name="uq_card_request_reference"),
            sa.UniqueConstraint("application_id","idempotency_key",name="uq_card_request_key"),
            *(sa.CheckConstraint(v,name=k) for k,v in CHECKS.items()))
    i=sa.inspect(op.get_bind())
    c={x["name"]:x for x in i.get_columns(TABLE)}
    if (set(c)!=set(STRINGS)|{"amount_minor","expires_on","version","created_at","updated_at"}
            or any(x["nullable"] for x in c.values())
            or any(not isinstance(c[k]["type"],sa.String) or c[k]["type"].length!=v for k,v in STRINGS.items())
            or i.get_pk_constraint(TABLE)["constrained_columns"]!=["id"]
            or not all(any(x["column_names"]==v for x in i.get_unique_constraints(TABLE)) for v in (["application_id","reference"],["application_id","idempotency_key"]))
            or not set(CHECKS)<={x["name"] for x in i.get_check_constraints(TABLE)}
            or not any(x["constrained_columns"]==["customer_id","application_id"] and x["referred_table"]=="payment_customers" and x["referred_columns"]==["id","application_id"] for x in i.get_foreign_keys(TABLE))):
        raise RuntimeError("Incompatible payment request schema")

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM "+TABLE)):
        raise RuntimeError("Refusing to erase payment request history")
    op.drop_table(TABLE)
