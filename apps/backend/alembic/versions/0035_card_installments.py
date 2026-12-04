"""Offline card installment reservations."""
from alembic import op
import sqlalchemy as sa

revision="0035_card_installments"
down_revision="0034_card_consents"
branch_labels=None
depends_on=None
TABLE="card_installments"
CHECKS={"ck_card_installment_terms":"amount_minor BETWEEN 1 AND 9999999999 AND version >= 0 AND consent_version >= 0",
        "ck_card_installment_state":"(state = 'planned' AND draft_id IS NULL) OR (state = 'reserved' AND draft_id IS NOT NULL) OR state = 'cancelled'"}


def upgrade():
    i=sa.inspect(op.get_bind())
    if i.has_table(TABLE):
        c={x["name"]:x for x in i.get_columns(TABLE)}
        if (set(c)!={"id","consent_id","draft_id","period","due_on","amount_minor","consent_version","version","state","created_at","updated_at"}
                or any(x["nullable"]!=(k=="draft_id") for k,x in c.items())
                or i.get_pk_constraint(TABLE)["constrained_columns"]!=["id"]
                or not all(any(x["column_names"]==v for x in i.get_unique_constraints(TABLE)) for v in (["draft_id"],["consent_id","period"]))
                or not set(CHECKS)<={x["name"] for x in i.get_check_constraints(TABLE)}
                or not all(any(x["constrained_columns"]==[k] and x["referred_table"]==v and x["referred_columns"]==["id"] for x in i.get_foreign_keys(TABLE)) for k,v in {"consent_id":"card_consents","draft_id":"collection_drafts"}.items())):
            raise RuntimeError("Incompatible installment schema")
        return
    op.create_table(TABLE,sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("consent_id",sa.String(36),sa.ForeignKey("card_consents.id",ondelete="RESTRICT"),nullable=False),
        sa.Column("draft_id",sa.String(36),sa.ForeignKey("collection_drafts.id",ondelete="RESTRICT"),nullable=True,unique=True),
        sa.Column("period",sa.String(7),nullable=False),sa.Column("due_on",sa.Date(),nullable=False),
        sa.Column("amount_minor",sa.BigInteger(),nullable=False),sa.Column("consent_version",sa.Integer(),nullable=False),
        sa.Column("version",sa.Integer(),nullable=False),sa.Column("state",sa.String(16),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint("consent_id","period",name="uq_card_installment_period"),
        *(sa.CheckConstraint(v,name=k) for k,v in CHECKS.items()))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM card_installments")):
        raise RuntimeError("Refusing to erase installment history")
    op.drop_table(TABLE)
