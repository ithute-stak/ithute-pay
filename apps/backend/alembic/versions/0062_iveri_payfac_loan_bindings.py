"""Bind PayFac loan holds to immutable authenticated lender assertions."""
from alembic import op
import sqlalchemy as sa

revision = "0062_iveri_payfac_loan_bindings"
down_revision = "0061_iveri_payfac_installments"
branch_labels = None
depends_on = None


def upgrade():
    # Bootstrap migrations can already have created current ORM metadata.
    from database.models.iveri_payfac import IVeriPayfacLoanBinding
    table = IVeriPayfacLoanBinding.__table__
    bind = op.get_bind()
    table.create(bind, checkfirst=True)
    inspector = sa.inspect(bind)
    actual = {c["name"]: c for c in inspector.get_columns(table.name)}
    if set(actual) != set(table.columns.keys()):
        raise RuntimeError("Incompatible loan binding columns")
    for column in table.columns:
        if (actual[column.name]["nullable"] != column.nullable or
                actual[column.name]["type"].compile(dialect=bind.dialect) !=
                column.type.compile(dialect=bind.dialect)):
            raise RuntimeError("Incompatible loan binding column")
    if inspector.get_pk_constraint(table.name)["constrained_columns"] != ["hold_id"]:
        raise RuntimeError("Incompatible loan binding primary key")
    checks = {c["name"] for c in inspector.get_check_constraints(table.name)}
    if "ck_payfac_loan_version" not in checks:
        raise RuntimeError("Missing loan binding checks")
    unique = {tuple(c["column_names"]) for c in inspector.get_unique_constraints(table.name)}
    if not {("snapshot_id",), ("route_installment_id",)} <= unique:
        raise RuntimeError("Missing unique loan binding references")
    fks = inspector.get_foreign_keys(table.name)
    for col, target, target_col in (
        ("hold_id", "loan_repayment_holds", "id"),
        ("snapshot_id", "lender_repayment_snapshots", "id"),
        ("route_installment_id", "iveri_payfac_installment_routes", "installment_id"),
    ):
        if not any(f["constrained_columns"] == [col] and
                   f["referred_table"] == target and f["referred_columns"] == [target_col] and
                   f.get("options", {}).get("ondelete") == "RESTRICT" for f in fks):
            raise RuntimeError("Missing loan binding scope foreign key")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM iveri_payfac_loan_bindings")):
        raise RuntimeError("Refusing to erase PayFac loan binding history")
    op.drop_table("iveri_payfac_loan_bindings")
