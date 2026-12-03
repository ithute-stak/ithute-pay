"""Persist offline commercial snapshots."""
from alembic import op
import sqlalchemy as sa

revision = "0025_iveri_pricing"
down_revision = "0024_iveri_observations"
branch_labels = None
depends_on = None


def upgrade():
    i = sa.inspect(op.get_bind())
    t = "iveri_pricing_snapshots"
    checks = {
        "ck_iveri_snapshot_amount": "amount_minor > 0 AND amount_minor <= 9999999999",
        "ck_iveri_snapshot_fees": "provider_cost_minor >= 0 AND commission_minor >= 0 AND provider_cost_minor + commission_minor <= amount_minor",
        "ck_iveri_snapshot_agreement": "(agreement_id IS NULL AND agreement_version IS NULL) OR (agreement_id IS NOT NULL AND agreement_version IS NOT NULL AND agreement_version > 0)",
        "ck_iveri_snapshot_source": "source = 'offline_fixture'",
    }
    if i.has_table(t):
        cols = {c["name"]: c for c in i.get_columns(t)}
        required = {"id","draft_id","amount_minor","provider_cost_minor","commission_minor","rate","source","created_at","updated_at"}
        if (set(cols) != required | {"agreement_id","agreement_version"}
                or any(cols[c]["nullable"] for c in required)
                or any(not isinstance(cols[c]["type"],sa.BigInteger) for c in ("amount_minor","provider_cost_minor","commission_minor"))
                or i.get_pk_constraint(t)["constrained_columns"] != ["id"]
                or not any(c["column_names"] == ["draft_id"] for c in i.get_unique_constraints(t))
                or not any(c["constrained_columns"] == ["draft_id"] and c["referred_table"] == "iveri_transaction_drafts" and c["referred_columns"] == ["id"] for c in i.get_foreign_keys(t))
                or not set(checks) <= {c["name"] for c in i.get_check_constraints(t)}):
            raise RuntimeError("Incompatible pricing snapshot schema")
        return
    op.create_table(t, sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("draft_id",sa.String(36),sa.ForeignKey("iveri_transaction_drafts.id"),nullable=False,unique=True),
        sa.Column("amount_minor",sa.BigInteger(),nullable=False),
        sa.Column("provider_cost_minor",sa.BigInteger(),nullable=False),
        sa.Column("commission_minor",sa.BigInteger(),nullable=False),
        sa.Column("rate",sa.String(80),nullable=False),
        sa.Column("agreement_id",sa.String(64),nullable=True),
        sa.Column("agreement_version",sa.Integer(),nullable=True),
        sa.Column("source",sa.String(24),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
        *(sa.CheckConstraint(expr,name=name) for name,expr in checks.items()))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM iveri_pricing_snapshots")):
        raise RuntimeError("Refusing to erase commercial snapshots")
    op.drop_table("iveri_pricing_snapshots")
