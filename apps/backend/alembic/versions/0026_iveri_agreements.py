"""iVeri commercial agreement rehearsal records."""
from alembic import op
import sqlalchemy as sa

revision = "0026_iveri_agreements"
down_revision = "0025_iveri_pricing"
branch_labels = None
depends_on = None


def upgrade():
    t = "iveri_agreements"
    i = sa.inspect(op.get_bind())
    checks = {
        "ck_iveri_agreement_version":"version > 0",
        "ck_iveri_agreement_status":"status IN ('draft','approved','retired')",
        "ck_iveri_agreement_rates":"card_rate BETWEEN 0 AND 100 AND recurring_rate BETWEEN 0 AND 100 AND batch_rate BETWEEN 0 AND 100 AND pos_rate BETWEEN 0 AND 100 AND refund_fee >= 0",
        "ck_iveri_agreement_approval":"(status = 'draft' AND approved_by IS NULL AND approved_at IS NULL) OR (status IN ('approved','retired') AND approved_by IS NOT NULL AND approved_at IS NOT NULL AND approved_by <> proposed_by)",
    }
    required = {"id","merchant_id","version","status","card_rate","recurring_rate","batch_rate","pos_rate","refund_fee","proposed_by","created_at","updated_at"}
    if i.has_table(t):
        c = {x["name"]:x for x in i.get_columns(t)}
        if (set(c) != required | {"approved_by","approved_at"} or any(c[k]["nullable"] for k in required)
                or i.get_pk_constraint(t)["constrained_columns"] != ["id"]
                or not any(x["column_names"] == ["merchant_id","version"] for x in i.get_unique_constraints(t))
                or not any(x["constrained_columns"] == ["merchant_id"] and x["referred_table"] == "merchants" and x["referred_columns"] == ["id"] for x in i.get_foreign_keys(t))
                or not set(checks) <= {x["name"] for x in i.get_check_constraints(t)}):
            raise RuntimeError("Incompatible iVeri agreement schema")
        return
    op.create_table(t,sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("merchant_id",sa.String(36),sa.ForeignKey("merchants.id"),nullable=False),
        sa.Column("version",sa.Integer(),nullable=False),
        sa.Column("status",sa.String(16),nullable=False),
        *(sa.Column(k,sa.Numeric(7,4),nullable=False) for k in ("card_rate","recurring_rate","batch_rate","pos_rate")),
        sa.Column("refund_fee",sa.Numeric(12,2),nullable=False),
        sa.Column("proposed_by",sa.String(36),nullable=False),
        sa.Column("approved_by",sa.String(36),nullable=True),
        sa.Column("approved_at",sa.DateTime(timezone=True),nullable=True),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint("merchant_id","version",name="uq_iveri_agreement_version"),
        *(sa.CheckConstraint(v,name=k) for k,v in checks.items()))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM iveri_agreements")):
        raise RuntimeError("Refusing to erase agreement history")
    op.drop_table("iveri_agreements")
