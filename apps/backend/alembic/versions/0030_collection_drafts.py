"""Persistent unified collection rehearsals."""
from alembic import op
import sqlalchemy as sa

revision = "0030_collection_drafts"
down_revision = "0029_iveri_journal_prep"
branch_labels = None
depends_on = None
TABLE = "collection_drafts"
CHECKS = {
    "ck_collection_draft_instrument":"(provider = 'mpesa' AND payment_method = 'mobile_money') OR (provider = 'iveri' AND payment_method = 'card')",
    "ck_collection_draft_amount":"amount_minor BETWEEN 1 AND 9999999999 AND currency = 'LSL'",
    "ck_collection_draft_state":"state IN ('draft','cancelled') AND version >= 0",
}
UNIQUE = {"uq_collection_draft_key":["application_id","idempotency_key"],
          "uq_collection_draft_reference":["application_id","reference"]}
STRINGS = {"id":36,"application_id":36,"idempotency_key":64,"reference":64,"fingerprint":64,
           "provider":16,"payment_method":16,"currency":3,"state":16}


def upgrade():
    i = sa.inspect(op.get_bind())
    if i.has_table(TABLE):
        c = {x["name"]:x for x in i.get_columns(TABLE)}
        if (set(c) != set(STRINGS)|{"amount_minor","version","created_at","updated_at"}
                or any(x["nullable"] for x in c.values())
                or any(not isinstance(c[k]["type"],sa.String) or c[k]["type"].length != v for k,v in STRINGS.items())
                or not isinstance(c["amount_minor"]["type"],sa.BigInteger)
                or i.get_pk_constraint(TABLE)["constrained_columns"] != ["id"]
                or not all(any(x["name"]==k and x["column_names"]==v for x in i.get_unique_constraints(TABLE)) for k,v in UNIQUE.items())
                or not set(CHECKS) <= {x["name"] for x in i.get_check_constraints(TABLE)}
                or not any(x["constrained_columns"]==["application_id"] and x["referred_table"]=="applications" and x["referred_columns"]==["id"] for x in i.get_foreign_keys(TABLE))):
            raise RuntimeError("Incompatible existing collection draft schema")
        return
    op.create_table(TABLE,
        sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("application_id",sa.String(36),sa.ForeignKey("applications.id"),nullable=False),
        *(sa.Column(k,sa.String(v),nullable=False) for k,v in STRINGS.items() if k not in {"id","application_id"}),
        sa.Column("amount_minor",sa.BigInteger(),nullable=False),
        sa.Column("version",sa.Integer(),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
        *(sa.UniqueConstraint(*v,name=k) for k,v in UNIQUE.items()),
        *(sa.CheckConstraint(v,name=k) for k,v in CHECKS.items()))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM collection_drafts")):
        raise RuntimeError("Refusing to erase unified collection history")
    op.drop_table(TABLE)
