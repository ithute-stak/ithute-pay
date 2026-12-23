"""Single-use authenticated QA sandbox debit attempts."""
from alembic import op
import sqlalchemy as sa

revision = "0079_ipay_sandbox_3ds"
down_revision = "0078_ipay_sandbox_cards"
branch_labels = None
depends_on = None


def upgrade():
    from database.models.sandbox_3ds import Sandbox3DS
    Sandbox3DS.__table__.create(op.get_bind(), checkfirst=True)


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM ipay_sandbox_3ds")):
        raise RuntimeError("Preserve sandbox debit history")
    op.drop_table("ipay_sandbox_3ds")
