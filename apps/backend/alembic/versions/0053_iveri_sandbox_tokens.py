"""Isolate encrypted sandbox provider tokens from synthetic payment fixtures."""
from alembic import op
import sqlalchemy as sa

revision="0053_iveri_sandbox_tokens"
down_revision="0052_iveri_command_claims"
branch_labels=None
depends_on=None
TABLE="payment_tokens"
NAME="ck_payment_token_state"
OLD="(state = 'fixture' AND ciphertext IS NOT NULL) OR (state = 'revoked' AND ciphertext IS NULL)"
NEW="(state IN ('fixture','sandbox_test') AND ciphertext IS NOT NULL) OR (state = 'revoked' AND ciphertext IS NULL)"


def _replace(expression):
    if NAME not in {c["name"] for c in sa.inspect(op.get_bind()).get_check_constraints(TABLE)}:
        raise RuntimeError("Missing payment token state constraint")
    with op.batch_alter_table(TABLE) as batch:
        batch.drop_constraint(NAME,type_="check")
        batch.create_check_constraint(NAME,expression)


def upgrade():
    _replace(NEW)


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM payment_tokens WHERE state = 'sandbox_test'")):
        raise RuntimeError("Revoke staged sandbox tokens before downgrade")
    _replace(OLD)
