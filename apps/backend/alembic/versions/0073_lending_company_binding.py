"""Add immutable company-to-test-application binding, without changing existing merchants."""
from alembic import op
import sqlalchemy as sa

revision = "0073_lending_company_binding"
down_revision = "0072_mpesa_certification"
branch_labels = None
depends_on = None


def upgrade():
    from database.models.lending_company import LendingCompanyBinding

    bind = op.get_bind()
    table = LendingCompanyBinding.__table__
    # The earliest revisions bootstrap current metadata on a fresh database.
    table.create(bind, checkfirst=True)
    inspector = sa.inspect(bind)
    columns = {c["name"]: c for c in inspector.get_columns(table.name)}
    if set(columns) != set(table.columns.keys()):
        raise RuntimeError("Incompatible lending binding schema")
    for column in table.columns:
        actual = columns[column.name]
        if actual["nullable"] != column.nullable or actual["type"].compile(dialect=bind.dialect) != column.type.compile(dialect=bind.dialect):
            raise RuntimeError("Incompatible lending binding column")
    if inspector.get_pk_constraint(table.name)["constrained_columns"] != list(table.primary_key.columns.keys()):
        raise RuntimeError("Incompatible lending binding primary key")
    unique = {tuple(c["column_names"]) for c in inspector.get_unique_constraints(table.name)}
    checks = {c["name"] for c in inspector.get_check_constraints(table.name)}
    foreign = inspector.get_foreign_keys(table.name)
    for constraint in table.constraints:
        if isinstance(constraint, sa.UniqueConstraint) and tuple(constraint.columns.keys()) not in unique:
            raise RuntimeError("Missing lending binding uniqueness")
        if isinstance(constraint, sa.CheckConstraint) and constraint.name not in checks:
            raise RuntimeError("Missing lending binding check")
        if isinstance(constraint, sa.ForeignKeyConstraint) and not any(
            f["constrained_columns"] == list(constraint.columns.keys())
            and f["referred_table"] == constraint.referred_table.name
            and f["referred_columns"] == [e.column.name for e in constraint.elements]
            and f.get("options", {}).get("ondelete") == "RESTRICT" for f in foreign
        ):
            raise RuntimeError("Missing lending binding foreign key")


def downgrade():
    bind = op.get_bind()
    if bind.scalar(sa.text("SELECT COUNT(*) FROM lending_company_bindings")):
        raise RuntimeError("Refusing to erase company identity bindings")
    op.drop_table("lending_company_bindings")
