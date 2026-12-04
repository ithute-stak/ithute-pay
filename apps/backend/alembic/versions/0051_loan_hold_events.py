"""Append-only repayment hold review and cancellation history."""
from alembic import op
import sqlalchemy as sa

revision="0051_loan_hold_events"
down_revision="0050_loan_repayment_holds"
branch_labels=None
depends_on=None
TABLE="loan_repayment_hold_events"

def upgrade():
    if not sa.inspect(op.get_bind()).has_table(TABLE):
        op.create_table(TABLE,
            sa.Column("id",sa.String(36),primary_key=True),
            sa.Column("hold_id",sa.String(36),sa.ForeignKey("loan_repayment_holds.id",ondelete="RESTRICT"),nullable=False),
            sa.Column("sequence",sa.Integer(),nullable=False),
            sa.Column("event",sa.String(24),nullable=False),
            sa.Column("reason",sa.String(32),nullable=False),
            sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
            sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
            sa.UniqueConstraint("hold_id","sequence",name="uq_loan_hold_event_sequence"),
            sa.UniqueConstraint("hold_id","event",name="uq_loan_hold_event_type"),
            sa.CheckConstraint("sequence BETWEEN 1 AND 2",name="ck_loan_hold_event_sequence"),
            sa.CheckConstraint("(event = 'review_required' AND sequence = 1 AND reason IN ('unknown_outcome','conflicting_evidence')) OR (event = 'cancelled_offline' AND reason = 'operator_cancelled')",name="ck_loan_hold_event_type"))
    i=sa.inspect(op.get_bind())
    cols={c["name"]:c for c in i.get_columns(TABLE)}
    if (set(cols)!={"id","hold_id","sequence","event","reason","created_at","updated_at"}
            or any(c["nullable"] for c in cols.values())
            or i.get_pk_constraint(TABLE)["constrained_columns"]!=["id"]
            or not {("hold_id","sequence"),("hold_id","event")}<={tuple(x["column_names"]) for x in i.get_unique_constraints(TABLE)}
            or not {"ck_loan_hold_event_sequence","ck_loan_hold_event_type"}<={x["name"] for x in i.get_check_constraints(TABLE)}
            or not any(x["constrained_columns"]==["hold_id"] and x["referred_table"]=="loan_repayment_holds"
                and x["referred_columns"]==["id"] for x in i.get_foreign_keys(TABLE))):
        raise RuntimeError("Incompatible loan hold event schema")

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM "+TABLE)):
        raise RuntimeError("Refusing to discard loan hold lifecycle history")
    op.drop_table(TABLE)
