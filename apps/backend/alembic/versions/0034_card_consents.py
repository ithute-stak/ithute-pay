"""Persist card consent rehearsal terms without enabling charges."""
from alembic import op
import sqlalchemy as sa

revision="0034_card_consents"
down_revision="0033_collection_binding"
branch_labels=None
depends_on=None
TABLE="card_consents"
STRINGS={"id":36,"token_id":36,"reference":64,"evidence_sha256":64,"credential_revision":64,
         "currency":3,"frequency":16,"state":16}
CHECKS={"ck_card_consent_amount":"maximum_minor BETWEEN 1 AND 9999999999 AND currency = 'LSL'",
        "ck_card_consent_terms":"starts_on <= ends_on AND frequency IN ('once','monthly')",
        "ck_card_consent_state":"state IN ('fixture','revoked') AND version >= 0 AND token_version >= 0"}


def upgrade():
    i=sa.inspect(op.get_bind())
    if i.has_table(TABLE):
        c={x["name"]:x for x in i.get_columns(TABLE)}
        if (set(c)!=set(STRINGS)|{"token_version","maximum_minor","starts_on","ends_on","version","created_at","updated_at"}
                or any(x["nullable"] for x in c.values())
                or any(not isinstance(c[k]["type"],sa.String) or c[k]["type"].length!=v for k,v in STRINGS.items())
                or not isinstance(c["maximum_minor"]["type"],sa.BigInteger)
                or i.get_pk_constraint(TABLE)["constrained_columns"]!=["id"]
                or not any(x["name"]=="uq_card_consent_reference" and x["column_names"]==["token_id","reference"] for x in i.get_unique_constraints(TABLE))
                or not set(CHECKS)<={x["name"] for x in i.get_check_constraints(TABLE)}
                or not any(x["constrained_columns"]==["token_id"] and x["referred_table"]=="payment_tokens" and x["referred_columns"]==["id"] for x in i.get_foreign_keys(TABLE))):
            raise RuntimeError("Incompatible card consent schema")
        return
    op.create_table(TABLE,sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("token_id",sa.String(36),sa.ForeignKey("payment_tokens.id",ondelete="RESTRICT"),nullable=False),
        *(sa.Column(k,sa.String(v),nullable=False) for k,v in STRINGS.items() if k not in {"id","token_id"}),
        sa.Column("token_version",sa.Integer(),nullable=False),sa.Column("maximum_minor",sa.BigInteger(),nullable=False),
        sa.Column("starts_on",sa.Date(),nullable=False),sa.Column("ends_on",sa.Date(),nullable=False),
        sa.Column("version",sa.Integer(),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint("token_id","reference",name="uq_card_consent_reference"),
        *(sa.CheckConstraint(v,name=k) for k,v in CHECKS.items()))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM card_consents")):
        raise RuntimeError("Refusing to erase consent history")
    op.drop_table(TABLE)
