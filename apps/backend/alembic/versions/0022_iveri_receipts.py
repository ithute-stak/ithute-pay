"""Persist unverified notification evidence."""
from alembic import op
import sqlalchemy as sa

revision = "0022_iveri_receipts"
down_revision = "0021_iveri_transaction_drafts"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    table = "iveri_notification_receipts"
    if inspector.has_table(table):
        columns = {c["name"]: c for c in inspector.get_columns(table)}
        if (set(columns) != {"id","draft_id","provider_identity","fingerprint","outcome","conflict_count","created_at","updated_at"}
                or any(c["nullable"] for c in columns.values())
                or inspector.get_pk_constraint(table)["constrained_columns"] != ["id"]
                or not any(c["column_names"] == ["provider_identity"] for c in inspector.get_unique_constraints(table))
                or not any(c["constrained_columns"] == ["draft_id"] and c["referred_table"] == "iveri_transaction_drafts"
                           and c["referred_columns"] == ["id"] for c in inspector.get_foreign_keys(table))
                or not {"ck_iveri_receipt_outcome","ck_iveri_receipt_conflicts"} <= {c["name"] for c in inspector.get_check_constraints(table)}):
            raise RuntimeError("Incompatible notification receipt schema")
        return
    op.create_table(table,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("draft_id", sa.String(36), sa.ForeignKey("iveri_transaction_drafts.id"), nullable=False),
        sa.Column("provider_identity", sa.String(73), nullable=False, unique=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("outcome", sa.String(24), nullable=False),
        sa.Column("conflict_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("outcome IN ('unverified_success','unverified_review')", name="ck_iveri_receipt_outcome"),
        sa.CheckConstraint("conflict_count >= 0", name="ck_iveri_receipt_conflicts"))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM iveri_notification_receipts")):
        raise RuntimeError("Refusing to erase notification history")
    op.drop_table("iveri_notification_receipts")
