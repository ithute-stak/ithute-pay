"""Add non-financial merchant M-PESA certification evidence and reviews."""
from alembic import op
import sqlalchemy as sa

revision = "0072_mpesa_certification"
down_revision = "0071_mpesa_direct_b2c_plans"
branch_labels = None
depends_on = None


def upgrade():
    from database.models.mpesa_certification import MpesaCertificationEvidence, MpesaCertificationReview
    bind = op.get_bind()
    for model in (MpesaCertificationEvidence, MpesaCertificationReview):
        table = model.__table__
        table.create(bind, checkfirst=True)
        inspector = sa.inspect(bind)
        columns = {c["name"]: c for c in inspector.get_columns(table.name)}
        if set(columns) != set(table.columns.keys()):
            raise RuntimeError("Incompatible M-PESA certification schema")
        for column in table.columns:
            actual = columns[column.name]
            if actual["nullable"] != column.nullable or actual["type"].compile(dialect=bind.dialect) != column.type.compile(dialect=bind.dialect):
                raise RuntimeError("Incompatible M-PESA certification column")
        if inspector.get_pk_constraint(table.name)["constrained_columns"] != list(table.primary_key.columns.keys()):
            raise RuntimeError("Incompatible M-PESA certification primary key")
        for constraint in table.constraints:
            if isinstance(constraint, sa.CheckConstraint) and constraint.name not in {c["name"] for c in inspector.get_check_constraints(table.name)}:
                raise RuntimeError("Missing M-PESA certification check")
            if isinstance(constraint, sa.UniqueConstraint) and tuple(constraint.columns.keys()) not in {tuple(c["column_names"]) for c in inspector.get_unique_constraints(table.name)}:
                raise RuntimeError("Missing M-PESA certification uniqueness")
            if isinstance(constraint, sa.ForeignKeyConstraint) and not any(
                f["constrained_columns"] == list(constraint.columns.keys()) and f["referred_table"] == constraint.referred_table.name
                and f["referred_columns"] == [e.column.name for e in constraint.elements] and f.get("options", {}).get("ondelete") == "RESTRICT"
                for f in inspector.get_foreign_keys(table.name)):
                raise RuntimeError("Missing M-PESA certification foreign key")


def downgrade():
    bind = op.get_bind()
    for name in ("mpesa_certification_reviews", "mpesa_certification_evidence"):
        if bind.scalar(sa.text("SELECT COUNT(*) FROM " + name)):
            raise RuntimeError("Refusing to erase certification history")
    op.drop_table("mpesa_certification_reviews")
    op.drop_table("mpesa_certification_evidence")
