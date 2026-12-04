"""Non-executable payment token fixtures."""
from alembic import op
import sqlalchemy as sa

revision="0032_payment_tokens"
down_revision="0031_payment_customers"
branch_labels=None
depends_on=None
TABLE="payment_tokens"
STRINGS={"id":36,"application_id":36,"customer_id":36,"public_token":68,"provider":16,
         "credential_revision":64,"provider_fingerprint":64,"state":16}
CHECKS={"ck_payment_token_provider":"provider = 'iveri' AND version >= 0",
        "ck_payment_token_state":"(state = 'fixture' AND ciphertext IS NOT NULL) OR (state = 'revoked' AND ciphertext IS NULL)"}


def upgrade():
    i=sa.inspect(op.get_bind())
    if i.has_table(TABLE):
        c={x["name"]:x for x in i.get_columns(TABLE)}
        if (set(c)!=set(STRINGS)|{"ciphertext","version","created_at","updated_at"}
                or any(x["nullable"]!=(k=="ciphertext") for k,x in c.items())
                or any(not isinstance(c[k]["type"],sa.String) or c[k]["type"].length!=v for k,v in STRINGS.items())
                or not isinstance(c["ciphertext"]["type"],sa.Text)
                or i.get_pk_constraint(TABLE)["constrained_columns"]!=["id"]
                or not all(any(x["column_names"]==v for x in i.get_unique_constraints(TABLE)) for v in (["public_token"],["application_id","provider_fingerprint"]))
                or not set(CHECKS)<={x["name"] for x in i.get_check_constraints(TABLE)}
                or not any(x["constrained_columns"]==["customer_id","application_id"] and x["referred_table"]=="payment_customers" and x["referred_columns"]==["id","application_id"] for x in i.get_foreign_keys(TABLE))):
            raise RuntimeError("Incompatible payment token schema")
        return
    op.create_table(TABLE,sa.Column("id",sa.String(36),primary_key=True),
        *(sa.Column(k,sa.String(v),nullable=False) for k,v in STRINGS.items() if k!="id"),
        sa.Column("ciphertext",sa.Text(),nullable=True),sa.Column("version",sa.Integer(),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
        sa.ForeignKeyConstraint(["customer_id","application_id"],["payment_customers.id","payment_customers.application_id"],name="fk_payment_token_customer_scope",ondelete="RESTRICT"),
        sa.UniqueConstraint("public_token"),
        sa.UniqueConstraint("application_id","provider_fingerprint",name="uq_payment_token_provider_identity"),
        *(sa.CheckConstraint(v,name=k) for k,v in CHECKS.items()))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM payment_tokens")):
        raise RuntimeError("Refusing to erase token identity history")
    op.drop_table(TABLE)
