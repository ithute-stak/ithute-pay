"""Separate signed live capture claims from sandbox fixtures."""
from alembic import op
import sqlalchemy as sa

revision = "0075_iveri_live_captures"
down_revision = "0074_lending_mpesa_requests"
branch_labels = None
depends_on = None


def upgrade():
    from database.models.iveri_capture import IVeriCapture
    bind = op.get_bind()
    table = IVeriCapture.__table__
    table.create(bind, checkfirst=True)
    inspect = sa.inspect(bind)
    unique = {tuple(c["column_names"]) for c in inspect.get_unique_constraints(table.name)}
    if (set(table.c.keys()) != {c["name"] for c in inspect.get_columns(table.name)}
            or not {("request_id",), ("consent_id",)} <= unique
            or inspect.get_pk_constraint(table.name)["constrained_columns"] != ["id"]):
        raise RuntimeError("Missing live enrollment replay guards")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM iveri_live_captures")):
        raise RuntimeError("Preserve live enrollment history")
    op.drop_table("iveri_live_captures")
