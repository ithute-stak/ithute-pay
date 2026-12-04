"""Durable offline collection-token associations."""
from alembic import op
import sqlalchemy as sa

revision="0033_collection_binding"
down_revision="0032_payment_tokens"
branch_labels=None
depends_on=None
TABLE="collection_token_bindings"
TARGETS={"draft_id":"collection_drafts","token_id":"payment_tokens"}


def upgrade():
    i=sa.inspect(op.get_bind())
    if i.has_table(TABLE):
        c={x["name"]:x for x in i.get_columns(TABLE)}
        if (set(c)!={"draft_id","token_id","credential_revision","token_version","request_fingerprint","created_at","updated_at"}
                or any(x["nullable"] for x in c.values())
                or i.get_pk_constraint(TABLE)["constrained_columns"]!=["draft_id"]
                or not all(any(x["constrained_columns"]==[k] and x["referred_table"]==v and x["referred_columns"]==["id"] for x in i.get_foreign_keys(TABLE)) for k,v in TARGETS.items())
                or "ck_collection_binding_version" not in {x["name"] for x in i.get_check_constraints(TABLE)}):
            raise RuntimeError("Incompatible collection token binding schema")
        return
    op.create_table(TABLE,
        sa.Column("draft_id",sa.String(36),sa.ForeignKey("collection_drafts.id",ondelete="RESTRICT"),primary_key=True),
        sa.Column("token_id",sa.String(36),sa.ForeignKey("payment_tokens.id",ondelete="RESTRICT"),nullable=False),
        sa.Column("credential_revision",sa.String(64),nullable=False),
        sa.Column("token_version",sa.Integer(),nullable=False),
        sa.Column("request_fingerprint",sa.String(64),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
        sa.CheckConstraint("token_version >= 0",name="ck_collection_binding_version"))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM collection_token_bindings")):
        raise RuntimeError("Refusing to erase token binding history")
    op.drop_table(TABLE)
