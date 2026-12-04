"""Offline POS rehearsal persistence."""
from alembic import op
import sqlalchemy as sa

revision="0040_card_pos"
down_revision="0039_card_payment_requests"
branch_labels=None
depends_on=None

def stamps():
    return [sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
            sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False)]

def ensure(table,strings,integers,checks,uniques,fk,target):
    if not sa.inspect(op.get_bind()).has_table(table):
        op.create_table(table,sa.Column("id",sa.String(36),primary_key=True),
            sa.Column(fk,sa.String(36),sa.ForeignKey(target+".id",ondelete="RESTRICT"),nullable=False),
            *(sa.Column(k,sa.String(v),nullable=False) for k,v in strings.items()),
            *(sa.Column(k,v,nullable=False) for k,v in integers.items()),
            *stamps(),*(sa.CheckConstraint(v,name=k) for k,v in checks.items()),
            *(sa.UniqueConstraint(*v,name=k) for k,v in uniques.items()))
    i=sa.inspect(op.get_bind())
    c={x["name"]:x for x in i.get_columns(table)}
    if (set(c)!=set(strings)|set(integers)|{"id",fk,"created_at","updated_at"}
            or any(x["nullable"] for x in c.values())
            or i.get_pk_constraint(table)["constrained_columns"]!=["id"]
            or not set(checks)<={x["name"] for x in i.get_check_constraints(table)}
            or not all(any(x["column_names"]==v for x in i.get_unique_constraints(table)) for v in uniques.values())
            or not any(x["constrained_columns"]==[fk] and x["referred_table"]==target and x["referred_columns"]==["id"] for x in i.get_foreign_keys(table))):
        raise RuntimeError("Incompatible POS rehearsal schema")

def upgrade():
    ensure("card_pos_terminals",{"device_make":64,"device_model":64,"device_serial":64,"terminal_code":8,
        "credential_revision":64,"state":16},{"version":sa.Integer()},
        {"ck_card_pos_terminal_state":"state IN ('fixture','revoked') AND version >= 0"},
        {"uq_card_pos_device":["device_make","device_serial"],"uq_card_pos_code":["application_id","terminal_code"]},
        "application_id","applications")
    ensure("card_pos_sales",{"idempotency_key":64,"reference":64,"credential_revision":64,"currency":3,"state":16},
        {"amount_minor":sa.BigInteger(),"terminal_version":sa.Integer()},
        {"ck_card_pos_sale_terms":"amount_minor BETWEEN 1 AND 9999999999 AND terminal_version >= 0 AND currency = 'LSL'",
         "ck_card_pos_sale_state":"state = 'blocked'"},
        {"uq_card_pos_sale_key":["terminal_id","idempotency_key"],"uq_card_pos_sale_ref":["terminal_id","reference"]},
        "terminal_id","card_pos_terminals")

def downgrade():
    for table in ("card_pos_sales","card_pos_terminals"):
        if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM "+table)):
            raise RuntimeError("Refusing to erase POS history")
    op.drop_table("card_pos_sales")
    op.drop_table("card_pos_terminals")
