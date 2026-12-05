"""Isolated sandbox installment planning, holds and cancellation."""
from alembic import op
import sqlalchemy as sa

revision="0055_iveri_sandbox_installments"
down_revision="0054_iveri_sandbox_mandates"
branch_labels=None
depends_on=None
TABLE="card_installments"
NAME="ck_card_installment_state"
OLD="(state = 'planned' AND draft_id IS NULL) OR (state = 'reserved' AND draft_id IS NOT NULL) OR state = 'cancelled'"
NEW="(state = 'planned' AND draft_id IS NULL) OR (state = 'reserved' AND draft_id IS NOT NULL) OR state = 'cancelled' OR (state IN ('sandbox_planned','sandbox_held','sandbox_cancel') AND draft_id IS NULL)"


def _replace(expression):
    if NAME not in {c["name"] for c in sa.inspect(op.get_bind()).get_check_constraints(TABLE)}:
        raise RuntimeError("Missing installment state constraint")
    with op.batch_alter_table(TABLE) as batch:
        batch.drop_constraint(NAME,type_="check")
        batch.create_check_constraint(NAME,expression)


def upgrade():
    _replace(NEW)


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM card_installments WHERE state IN ('sandbox_planned','sandbox_held','sandbox_cancel')")):
        raise RuntimeError("Refusing to discard sandbox installment history")
    _replace(OLD)
