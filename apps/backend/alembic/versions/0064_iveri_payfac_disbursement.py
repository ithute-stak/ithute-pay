"""Add non-executable synthetic loan disbursement instructions."""
from alembic import op
import sqlalchemy as sa

revision = "0064_iveri_payfac_disbursement"
down_revision = "0063_iveri_payfac_split"
branch_labels = None
depends_on = None


def upgrade():
    from database.models.iveri_payfac import IVeriPayfacDisbursement
    bind = op.get_bind()
    for cls in (IVeriPayfacDisbursement,):
        table = cls.__table__
        table.create(bind, checkfirst=True)
        inspector = sa.inspect(bind)
        columns = {c["name"]: c for c in inspector.get_columns(table.name)}
        if set(columns) != set(table.columns.keys()):
            raise RuntimeError("Incompatible PayFac disbursement columns")
        for column in table.columns:
            actual = columns[column.name]
            if (actual["nullable"] != column.nullable or actual["type"].compile(dialect=bind.dialect)
                    != column.type.compile(dialect=bind.dialect)):
                raise RuntimeError("Incompatible PayFac disbursement column")
        if inspector.get_pk_constraint(table.name)["constrained_columns"] != list(table.primary_key.columns.keys()):
            raise RuntimeError("Incompatible PayFac disbursement primary key")
        for constraint in table.constraints:
            if isinstance(constraint, sa.CheckConstraint):
                if constraint.name not in {c["name"] for c in inspector.get_check_constraints(table.name)}:
                    raise RuntimeError("Missing PayFac disbursement check")
            elif isinstance(constraint, sa.UniqueConstraint):
                if tuple(constraint.columns.keys()) not in {tuple(c["column_names"]) for c in inspector.get_unique_constraints(table.name)}:
                    raise RuntimeError("Missing PayFac disbursement unique reference")
            elif isinstance(constraint, sa.ForeignKeyConstraint):
                if not any(f["constrained_columns"] == list(constraint.columns.keys())
                           and f["referred_table"] == constraint.referred_table.name
                           and f["referred_columns"] == [e.column.name for e in constraint.elements]
                           and f.get("options", {}).get("ondelete") == "RESTRICT"
                           for f in inspector.get_foreign_keys(table.name)):
                    raise RuntimeError("Missing PayFac disbursement foreign key")


def downgrade():
    bind = op.get_bind()
    tables = ("iveri_payfac_disbursements",)
    for table in tables:
        if bind.scalar(sa.text("SELECT COUNT(*) FROM " + table)):
            raise RuntimeError("Refusing to erase PayFac disbursement history")
    for table in tables:
        op.drop_table(table)

