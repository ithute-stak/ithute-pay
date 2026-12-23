"""Isolated simulator cards for approved direct profiles."""
from alembic import op
import sqlalchemy as sa

revision = "0078_ipay_sandbox_cards"
down_revision = "0077_ipay_customer_links"
branch_labels = None
depends_on = None


def upgrade():
    from database.models.sandbox_card import SandboxCard
    SandboxCard.__table__.create(op.get_bind(), checkfirst=True)


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM ipay_sandbox_cards")):
        raise RuntimeError("Preserve sandbox consent records")
    op.drop_table("ipay_sandbox_cards")
