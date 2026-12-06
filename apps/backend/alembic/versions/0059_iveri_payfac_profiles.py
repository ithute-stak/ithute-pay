"""Add non-executable iVeri PayFac profile rehearsal metadata."""
from alembic import op
import sqlalchemy as sa

revision = "0059_iveri_payfac_profiles"
down_revision = "0058_synthetic_invoices"
branch_labels = None
depends_on = None


def upgrade():
    # Early bootstrap migrations may create current ORM metadata already.
    from database.models.iveri_payfac import IVeriPayfacProfile
    table = IVeriPayfacProfile.__table__
    bind = op.get_bind()
    table.create(bind, checkfirst=True)
    inspector = sa.inspect(bind)
    actual = {c["name"]: c for c in inspector.get_columns(table.name)}
    if set(actual) != set(table.columns.keys()):
        raise RuntimeError("Incompatible PayFac profile columns")
    for column in table.columns:
        if (actual[column.name]["nullable"] != column.nullable or
            actual[column.name]["type"].compile(dialect=bind.dialect) != column.type.compile(dialect=bind.dialect)):
            raise RuntimeError("Incompatible PayFac profile column")
    if inspector.get_pk_constraint(table.name)["constrained_columns"] != ["application_id"]:
        raise RuntimeError("Incompatible PayFac profile primary key")
    for constraint in table.constraints:
        if isinstance(constraint, sa.UniqueConstraint):
            if not any(x["column_names"] == list(constraint.columns.keys())
                       for x in inspector.get_unique_constraints(table.name)):
                raise RuntimeError("Missing PayFac uniqueness")
        elif isinstance(constraint, sa.CheckConstraint):
            if not any(x["name"] == constraint.name for x in inspector.get_check_constraints(table.name)):
                raise RuntimeError("Missing PayFac check")
        elif isinstance(constraint, sa.ForeignKeyConstraint):
            if not any(x["constrained_columns"] == list(constraint.columns.keys())
                       and x["referred_table"] == "applications" and x["referred_columns"] == ["id"]
                       and x.get("options", {}).get("ondelete") == "RESTRICT"
                       for x in inspector.get_foreign_keys(table.name)):
                raise RuntimeError("Missing PayFac scope foreign key")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM iveri_payfac_profiles")):
        raise RuntimeError("Refusing to erase PayFac profile history")
    op.drop_table("iveri_payfac_profiles")
