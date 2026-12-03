"""Bind prepared attempts to encrypted credential revisions."""
from alembic import op
import sqlalchemy as sa

revision = "0027_iveri_credential_binding"
down_revision = "0026_iveri_agreements"
branch_labels = None
depends_on = None


def upgrade():
    cols = {c["name"]: c for c in sa.inspect(op.get_bind()).get_columns("iveri_attempts")}
    if "credential_revision" not in cols:
        op.add_column("iveri_attempts", sa.Column("credential_revision", sa.String(64), nullable=True))
    elif not isinstance(cols["credential_revision"]["type"], sa.String) or cols["credential_revision"]["type"].length != 64:
        raise RuntimeError("Incompatible credential revision column")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM iveri_attempts WHERE credential_revision IS NOT NULL")):
        raise RuntimeError("Refusing to erase credential binding history")
    op.drop_column("iveri_attempts", "credential_revision")
