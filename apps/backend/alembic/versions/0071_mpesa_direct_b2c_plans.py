"""Add durable non-financial direct B2C plan and independent review records."""
from alembic import op
import sqlalchemy as sa

revision = "0071_mpesa_direct_b2c_plans"
down_revision = "0070_mpesa_direct_b2b_requests"
branch_labels = None
depends_on = None


def upgrade():
    from database.models.mpesa_direct_disbursement import MpesaDirectDisbursementPlan
    table = MpesaDirectDisbursementPlan.__table__
    bind = op.get_bind()
    table.create(bind, checkfirst=True)
    inspector = sa.inspect(bind)
    columns = {c["name"]: c for c in inspector.get_columns(table.name)}
    if set(columns) != set(table.columns.keys()):
        raise RuntimeError("Incompatible direct B2C plan columns")
    for column in table.columns:
        actual = columns[column.name]
        if (actual["nullable"] != column.nullable or actual["type"].compile(dialect=bind.dialect)
                != column.type.compile(dialect=bind.dialect)):
            raise RuntimeError("Incompatible direct B2C plan column")
    if inspector.get_pk_constraint(table.name)["constrained_columns"] != list(table.primary_key.columns.keys()):
        raise RuntimeError("Incompatible direct B2C plan primary key")
    for constraint in table.constraints:
        if isinstance(constraint, sa.CheckConstraint):
            if constraint.name not in {c["name"] for c in inspector.get_check_constraints(table.name)}:
                raise RuntimeError("Missing direct B2C plan check")
        elif isinstance(constraint, sa.UniqueConstraint):
            if tuple(constraint.columns.keys()) not in {tuple(c["column_names"]) for c in inspector.get_unique_constraints(table.name)}:
                raise RuntimeError("Missing direct B2C unique reference")
        elif isinstance(constraint, sa.ForeignKeyConstraint):
            if not any(f["constrained_columns"] == list(constraint.columns.keys())
                       and f["referred_table"] == constraint.referred_table.name
                       and f["referred_columns"] == [e.column.name for e in constraint.elements]
                       and f.get("options", {}).get("ondelete") == "RESTRICT"
                       for f in inspector.get_foreign_keys(table.name)):
                raise RuntimeError("Missing direct B2C restricted foreign key")


def downgrade():
    bind = op.get_bind()
    if bind.scalar(sa.text("SELECT COUNT(*) FROM mpesa_direct_disbursement_plans")):
        raise RuntimeError("Refusing to erase direct B2C plan history")
    op.drop_table("mpesa_direct_disbursement_plans")
