"""Persist internal certification reviews, never provider authorization."""
from alembic import op
import sqlalchemy as sa

revision = "0028_iveri_certification"
down_revision = "0027_iveri_credential_binding"
branch_labels = None
depends_on = None


def upgrade():
    t = "iveri_certification_records"
    i = sa.inspect(op.get_bind())
    unique = ["application_id","credential_revision","requirement","evidence_sha256"]
    checks = {
        "ck_iveri_cert_status":"status IN ('submitted','reviewed','rejected')",
        "ck_iveri_cert_review":"(status = 'submitted' AND reviewed_by IS NULL AND reviewed_at IS NULL) OR (status IN ('reviewed','rejected') AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL AND reviewed_by <> submitted_by)",
    }
    required = {"id","application_id","credential_revision","requirement","evidence_sha256","submitted_by","status","created_at","updated_at"}
    if i.has_table(t):
        c = {x["name"]:x for x in i.get_columns(t)}
        if (set(c) != required | {"reviewed_by","reviewed_at"} or any(c[k]["nullable"] for k in required)
                or i.get_pk_constraint(t)["constrained_columns"] != ["id"]
                or not any(x["column_names"] == unique for x in i.get_unique_constraints(t))
                or not any(x["constrained_columns"] == ["application_id"] and x["referred_table"] == "applications" and x["referred_columns"] == ["id"] for x in i.get_foreign_keys(t))
                or not set(checks) <= {x["name"] for x in i.get_check_constraints(t)}):
            raise RuntimeError("Incompatible certification record schema")
        return
    op.create_table(t,sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("application_id",sa.String(36),sa.ForeignKey("applications.id"),nullable=False),
        *(sa.Column(k,sa.String(64),nullable=False) for k in ("credential_revision","requirement","evidence_sha256")),
        sa.Column("submitted_by",sa.String(36),nullable=False),
        sa.Column("reviewed_by",sa.String(36),nullable=True),
        sa.Column("reviewed_at",sa.DateTime(timezone=True),nullable=True),
        sa.Column("status",sa.String(20),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint(*unique,name="uq_iveri_cert_evidence"),
        *(sa.CheckConstraint(v,name=k) for k,v in checks.items()))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM iveri_certification_records")):
        raise RuntimeError("Refusing to erase certification review history")
    op.drop_table("iveri_certification_records")
