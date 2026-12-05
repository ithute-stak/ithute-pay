"""Allow isolated, non-authorizing sandbox mandate drafts."""
from alembic import op
import sqlalchemy as sa

revision="0054_iveri_sandbox_mandates"
down_revision="0053_iveri_sandbox_tokens"
branch_labels=None
depends_on=None

TABLE="card_consents"
NAME="ck_card_consent_state"
OLD="state IN ('fixture','revoked') AND version >= 0 AND token_version >= 0"
NEW="state IN ('fixture','sandbox_test','revoked') AND version >= 0 AND token_version >= 0"


def _replace(expression):
    if NAME not in {c["name"] for c in sa.inspect(op.get_bind()).get_check_constraints(TABLE)}:
        raise RuntimeError("Missing card consent lifecycle constraint")
    with op.batch_alter_table(TABLE) as batch:
        batch.drop_constraint(NAME,type_="check")
        batch.create_check_constraint(NAME,expression)


def upgrade():
    _replace(NEW)


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM card_consents WHERE state = 'sandbox_test'")):
        raise RuntimeError("Revoke sandbox mandate drafts before downgrade")
    _replace(OLD)
