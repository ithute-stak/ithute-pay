"""Application-scoped customer registry."""
from alembic import op
import sqlalchemy as sa

revision = "0031_payment_customers"
down_revision = "0030_collection_drafts"
branch_labels = None
depends_on = None
TABLE = "payment_customers"
UNIQUE = {"uq_payment_customer_reference":["application_id","external_reference"],
          "uq_payment_customer_key":["application_id","idempotency_key"],
          "uq_payment_customer_scope":["id","application_id"]}
STRINGS = {"id":36,"application_id":36,"external_reference":64,"idempotency_key":64,"state":16}
CHECK = "state IN ('active','disabled') AND version >= 0"


def upgrade():
    i=sa.inspect(op.get_bind())
    if i.has_table(TABLE):
        c={x["name"]:x for x in i.get_columns(TABLE)}
        if (set(c)!=set(STRINGS)|{"version","created_at","updated_at"}
                or any(x["nullable"] for x in c.values())
                or any(not isinstance(c[k]["type"],sa.String) or c[k]["type"].length!=v for k,v in STRINGS.items())
                or not isinstance(c["version"]["type"],sa.Integer)
                or i.get_pk_constraint(TABLE)["constrained_columns"]!=["id"]
                or not all(any(x["name"]==k and x["column_names"]==v for x in i.get_unique_constraints(TABLE)) for k,v in UNIQUE.items())
                or "ck_payment_customer_state" not in {x["name"] for x in i.get_check_constraints(TABLE)}
                or not any(x["constrained_columns"]==["application_id"] and x["referred_table"]=="applications" and x["referred_columns"]==["id"] for x in i.get_foreign_keys(TABLE))):
            raise RuntimeError("Incompatible customer registry schema")
        return
    op.create_table(TABLE,sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("application_id",sa.String(36),sa.ForeignKey("applications.id"),nullable=False),
        *(sa.Column(k,sa.String(v),nullable=False) for k,v in STRINGS.items() if k not in {"id","application_id"}),
        sa.Column("version",sa.Integer(),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
        *(sa.UniqueConstraint(*v,name=k) for k,v in UNIQUE.items()),
        sa.CheckConstraint(CHECK,name="ck_payment_customer_state"))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM payment_customers")):
        raise RuntimeError("Refusing to erase customer identity history")
    op.drop_table(TABLE)
