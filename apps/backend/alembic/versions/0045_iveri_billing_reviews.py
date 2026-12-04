"""Independent non-financial billing reviews."""
from alembic import op
import sqlalchemy as sa

revision="0045_iveri_billing_reviews"
down_revision="0044_iveri_billing_previews"
branch_labels=None
depends_on=None
TABLE="iveri_billing_reviews"
CHECKS={
    "ck_iveri_billing_review_state":"(state = 'submitted' AND version = 0 AND reviewed_by IS NULL AND reviewed_at IS NULL AND decision_reason IS NULL) OR (state IN ('reviewed','rejected') AND version = 1 AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL AND reviewed_by <> submitted_by AND decision_reason IS NOT NULL)",
    "ck_iveri_billing_review_reason":"decision_reason IS NULL OR (state = 'reviewed' AND decision_reason = 'evidence_matched') OR (state = 'rejected' AND decision_reason IN ('history_changed','evidence_incomplete','other_discrepancy'))"}
def upgrade():
    if not sa.inspect(op.get_bind()).has_table(TABLE):
        op.create_table(TABLE,
            sa.Column("preview_id",sa.String(36),sa.ForeignKey("iveri_billing_previews.id",ondelete="RESTRICT"),primary_key=True),
            sa.Column("evidence_sha256",sa.String(64),nullable=False),
            sa.Column("submitted_by",sa.String(36),nullable=False),
            sa.Column("reviewed_by",sa.String(36),nullable=True),
            sa.Column("reviewed_at",sa.DateTime(timezone=True),nullable=True),
            sa.Column("state",sa.String(16),nullable=False),
            sa.Column("version",sa.Integer(),nullable=False),
            sa.Column("decision_reason",sa.String(32),nullable=True),
            sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
            sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
            *(sa.CheckConstraint(v,name=k) for k,v in CHECKS.items()))
    i=sa.inspect(op.get_bind())
    cols={x["name"]:x for x in i.get_columns(TABLE)}
    if (set(cols)!={"preview_id","evidence_sha256","submitted_by","reviewed_by","reviewed_at","state","version","decision_reason","created_at","updated_at"}
            or any(x["nullable"]!=(k in {"reviewed_by","reviewed_at","decision_reason"}) for k,x in cols.items())
            or i.get_pk_constraint(TABLE)["constrained_columns"]!=["preview_id"]
            or not set(CHECKS)<={x["name"] for x in i.get_check_constraints(TABLE)}
            or not any(x["constrained_columns"]==["preview_id"] and x["referred_table"]=="iveri_billing_previews" and x["referred_columns"]==["id"] for x in i.get_foreign_keys(TABLE))):
        raise RuntimeError("Incompatible billing review schema")
def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM "+TABLE)):
        raise RuntimeError("Refusing to erase billing review history")
    op.drop_table(TABLE)
