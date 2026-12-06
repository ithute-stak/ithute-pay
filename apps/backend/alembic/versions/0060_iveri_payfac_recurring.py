"""Add independently reviewed recurring master application mappings."""
from alembic import op
import sqlalchemy as sa

revision = "0060_iveri_payfac_recurring"
down_revision = "0059_iveri_payfac_profiles"
branch_labels = None
depends_on = None


def upgrade():
    # Bootstrap migrations can already have created current ORM metadata.
    from database.models.iveri_payfac import IVeriPayfacRecurringMapping
    table = IVeriPayfacRecurringMapping.__table__
    bind = op.get_bind()
    table.create(bind, checkfirst=True)
    inspector = sa.inspect(bind)
    actual = {c["name"]: c for c in inspector.get_columns(table.name)}
    if set(actual) != set(table.columns.keys()):
        raise RuntimeError("Incompatible recurring mapping columns")
    for column in table.columns:
        if (actual[column.name]["nullable"] != column.nullable or
                actual[column.name]["type"].compile(dialect=bind.dialect) !=
                column.type.compile(dialect=bind.dialect)):
            raise RuntimeError("Incompatible recurring mapping column")
    if inspector.get_pk_constraint(table.name)["constrained_columns"] != ["application_id"]:
        raise RuntimeError("Incompatible recurring mapping primary key")
    checks = {c["name"] for c in inspector.get_check_constraints(table.name)}
    if not {"ck_payfac_recurring_distinct", "ck_payfac_recurring_version",
            "ck_payfac_recurring_review"} <= checks:
        raise RuntimeError("Missing recurring mapping checks")
    fks = inspector.get_foreign_keys(table.name)
    for col, target, target_col in (
        ("application_id", "iveri_payfac_profiles", "application_id"),
        ("recurring_application_id", "applications", "id"),
    ):
        if not any(f["constrained_columns"] == [col] and
                   f["referred_table"] == target and f["referred_columns"] == [target_col] and
                   f.get("options", {}).get("ondelete") == "RESTRICT" for f in fks):
            raise RuntimeError("Missing recurring mapping scope foreign key")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM iveri_payfac_recurring_mappings")):
        raise RuntimeError("Refusing to erase PayFac recurring mapping history")
    op.drop_table("iveri_payfac_recurring_mappings")
