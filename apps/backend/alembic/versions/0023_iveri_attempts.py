"""Persist non-dispatchable attempt identities."""
from alembic import op
import sqlalchemy as sa

revision = "0023_iveri_attempts"
down_revision = "0022_iveri_receipts"
branch_labels = None
depends_on = None


def upgrade():
    i = sa.inspect(op.get_bind())
    t = "iveri_attempts"
    if i.has_table(t):
        c = {x["name"]: x for x in i.get_columns(t)}
        u = {tuple(x["column_names"]) for x in i.get_unique_constraints(t)}
        if (set(c) - {"credential_revision"} != {"id","draft_id","provider_application_id","trace","state","created_at","updated_at"}
                or any(x["nullable"] for k,x in c.items() if k != "credential_revision")
                or i.get_pk_constraint(t)["constrained_columns"] != ["id"]
                or not {("draft_id",),("trace",)} <= u
                or not any(x["constrained_columns"] == ["draft_id"] and x["referred_table"] == "iveri_transaction_drafts"
                           and x["referred_columns"] == ["id"] for x in i.get_foreign_keys(t))
                or "ck_iveri_attempt_prepared" not in {x["name"] for x in i.get_check_constraints(t)}):
            raise RuntimeError("Incompatible iVeri attempt schema")
        return
    op.create_table(t, sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("draft_id",sa.String(36),sa.ForeignKey("iveri_transaction_drafts.id"),nullable=False,unique=True),
        sa.Column("provider_application_id",sa.String(36),nullable=False),
        sa.Column("trace",sa.String(64),nullable=False,unique=True),
        sa.Column("state",sa.String(24),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
        sa.CheckConstraint("state = 'prepared'",name="ck_iveri_attempt_prepared"))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM iveri_attempts")):
        raise RuntimeError("Refusing to erase attempt identities")
    op.drop_table("iveri_attempts")
