"""Persist offline scheduled installment PayFac routing evidence."""
from alembic import op
import sqlalchemy as sa

revision = "0061_iveri_payfac_installments"
down_revision = "0060_iveri_payfac_recurring"
branch_labels = None
depends_on = None


def upgrade():
    # Bootstrap migrations can already have created current ORM metadata.
    from database.models.iveri_payfac import IVeriPayfacInstallmentRoute
    table = IVeriPayfacInstallmentRoute.__table__
    bind = op.get_bind()
    table.create(bind, checkfirst=True)
    inspector = sa.inspect(bind)
    actual = {c["name"]: c for c in inspector.get_columns(table.name)}
    if set(actual) != set(table.columns.keys()):
        raise RuntimeError("Incompatible installment route columns")
    for column in table.columns:
        if (actual[column.name]["nullable"] != column.nullable or
                actual[column.name]["type"].compile(dialect=bind.dialect) !=
                column.type.compile(dialect=bind.dialect)):
            raise RuntimeError("Incompatible installment route column")
    if inspector.get_pk_constraint(table.name)["constrained_columns"] != ["installment_id"]:
        raise RuntimeError("Incompatible installment route primary key")
    checks = {c["name"] for c in inspector.get_check_constraints(table.name)}
    if not {"ck_payfac_installment_roles", "ck_payfac_installment_versions",
            "ck_payfac_installment_rehearsal"} <= checks:
        raise RuntimeError("Missing installment route checks")
    if ["draft_id"] not in [c["column_names"] for c in inspector.get_unique_constraints(table.name)]:
        raise RuntimeError("Missing unique installment route draft")
    fks = inspector.get_foreign_keys(table.name)
    for col, target, target_col in (
        ("installment_id", "card_installments", "id"),
        ("draft_id", "collection_drafts", "id"),
        ("application_id", "iveri_payfac_recurring_mappings", "application_id"),
        ("initial_application_id", "applications", "id"),
        ("recurring_application_id", "applications", "id"),
    ):
        if not any(f["constrained_columns"] == [col] and
                   f["referred_table"] == target and f["referred_columns"] == [target_col] and
                   f.get("options", {}).get("ondelete") == "RESTRICT" for f in fks):
            raise RuntimeError("Missing installment route scope foreign key")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM iveri_payfac_installment_routes")):
        raise RuntimeError("Refusing to erase PayFac installment route history")
    op.drop_table("iveri_payfac_installment_routes")
