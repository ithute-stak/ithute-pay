"""Single-use customer approvals and revocable card display metadata."""
from alembic import op
import sqlalchemy as sa

revision = "0076_iveri_customer_cards"
down_revision = "0075_iveri_live_captures"
branch_labels = None
depends_on = None


def upgrade():
    from database.models.iveri_capture import IVeriCard
    bind = op.get_bind()
    table = IVeriCard.__table__
    table.create(bind, checkfirst=True)
    inspector = sa.inspect(bind)
    if (inspector.get_pk_constraint(table.name)["constrained_columns"] != ["id"]
            or not any(c["column_names"] == ["session_digest"]
                       for c in inspector.get_unique_constraints(table.name))):
        raise RuntimeError("Missing card consent replay protection")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM iveri_customer_cards")):
        raise RuntimeError("Preserve customer approval history")
    op.drop_table("iveri_customer_cards")
