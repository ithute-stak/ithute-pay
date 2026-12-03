"""Persist offline verification observations."""
from alembic import op
import sqlalchemy as sa

revision = "0024_iveri_observations"
down_revision = "0023_iveri_attempts"
branch_labels = None
depends_on = None


def upgrade():
    i = sa.inspect(op.get_bind())
    t = "iveri_verification_observations"
    if i.has_table(t):
        cols = {c["name"]: c for c in i.get_columns(t)}
        required = {"id","attempt_id","outcome","source","created_at","updated_at"}
        if (set(cols) != required | {"code","request_id"}
                or any(cols[c]["nullable"] for c in required)
                or i.get_pk_constraint(t)["constrained_columns"] != ["id"]
                or not any(c["constrained_columns"] == ["attempt_id"] and c["referred_table"] == "iveri_attempts"
                           and c["referred_columns"] == ["id"] for c in i.get_foreign_keys(t))
                or not {"ck_iveri_observation_source","ck_iveri_observation_outcome"} <= {c["name"] for c in i.get_check_constraints(t)}):
            raise RuntimeError("Incompatible verification observation schema")
        return
    op.create_table(t,
        sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("attempt_id",sa.String(36),sa.ForeignKey("iveri_attempts.id"),nullable=False),
        sa.Column("outcome",sa.String(32),nullable=False),
        sa.Column("code",sa.String(3),nullable=True),
        sa.Column("request_id",sa.String(36),nullable=True),
        sa.Column("source",sa.String(24),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
        sa.CheckConstraint("source = 'offline_fixture'",name="ck_iveri_observation_source"),
        sa.CheckConstraint("outcome IN ('unknown','correlation_mismatch','review_required','unverified_reported_approval')",name="ck_iveri_observation_outcome"))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM iveri_verification_observations")):
        raise RuntimeError("Refusing to erase verification history")
    op.drop_table("iveri_verification_observations")
