"""Add durable non-executable lending request identity and cancellation."""
from alembic import op
import sqlalchemy as sa

revision = "0074_lending_mpesa_requests"
down_revision = "0073_lending_company_binding"
branch_labels = None
depends_on = None


def upgrade():
    from database.models.lending_mpesa_request import LendingMpesaRequest

    bind = op.get_bind()
    table = LendingMpesaRequest.__table__
    # Older bootstrap revisions create current ORM metadata on clean installs.
    table.create(bind, checkfirst=True)
    inspector = sa.inspect(bind)
    columns = {c["name"]: c for c in inspector.get_columns(table.name)}
    if set(columns) != set(table.columns.keys()):
        raise RuntimeError("Incompatible lending request schema")
    for column in table.columns:
        actual = columns[column.name]
        if actual["nullable"] != column.nullable or actual["type"].compile(dialect=bind.dialect) != column.type.compile(dialect=bind.dialect):
            raise RuntimeError("Incompatible lending request column")
    if inspector.get_pk_constraint(table.name)["constrained_columns"] != list(table.primary_key.columns.keys()):
        raise RuntimeError("Incompatible lending request primary key")
    unique = {tuple(c["column_names"]) for c in inspector.get_unique_constraints(table.name)}
    checks = {c["name"] for c in inspector.get_check_constraints(table.name)}
    foreign = inspector.get_foreign_keys(table.name)
    for constraint in table.constraints:
        if isinstance(constraint, sa.UniqueConstraint) and tuple(constraint.columns.keys()) not in unique:
            raise RuntimeError("Missing lending request uniqueness")
        if isinstance(constraint, sa.CheckConstraint) and constraint.name not in checks:
            raise RuntimeError("Missing lending request check")
        if isinstance(constraint, sa.ForeignKeyConstraint) and not any(
            f["constrained_columns"] == list(constraint.columns.keys())
            and f["referred_table"] == constraint.referred_table.name
            and f["referred_columns"] == [e.column.name for e in constraint.elements]
            and f.get("options", {}).get("ondelete") == "RESTRICT" for f in foreign
        ):
            raise RuntimeError("Missing lending request foreign key")
    # Verify the actual predicate as well as the unique column names. SQLite
    # and PostgreSQL reflect the predicate using different text representations.
    indexes = {idx["name"]: idx for idx in inspector.get_indexes(table.name)}
    active = indexes.get("uq_lending_open_loan", {})
    where = active.get("dialect_options", {}).get(f"{bind.dialect.name}_where")
    normalized = str(where).lower().replace("::character varying", "").replace("::text", "").replace("(", "").replace(")", "").replace(" ", "")
    if not active.get("unique") or active.get("column_names") != ["merchant_id", "loan_reference"] or normalized != "status='prepared'":
        raise RuntimeError("Missing lending request open-loan guard")
    if indexes.get("ix_lending_request_scope", {}).get("column_names") != ["binding_id", "application_id", "id"]:
        raise RuntimeError("Missing lending request scope index")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM lending_mpesa_requests")):
        raise RuntimeError("Refusing to erase durable lending requests")
    op.drop_table("lending_mpesa_requests")
