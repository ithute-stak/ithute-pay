"""Record synthetic authorization evidence without enabling financial activity."""
from alembic import op
import sqlalchemy as sa

revision="0057_sandbox_auth_evidence"
down_revision="0056_repayment_snapshots"
branch_labels=None
depends_on=None
TABLE="sandbox_authorization_evidence"


def upgrade():
    if not sa.inspect(op.get_bind()).has_table(TABLE):
        op.create_table(TABLE,
            sa.Column("consent_id",sa.String(36),sa.ForeignKey("card_consents.id",ondelete="RESTRICT"),primary_key=True),
            sa.Column("mandate_version",sa.Integer(),nullable=False),
            sa.Column("profile_version",sa.Integer(),nullable=False),
            sa.Column("recorded_on",sa.Date(),nullable=False),
            sa.Column("partial_amount_allowed",sa.Boolean(),nullable=False),
            sa.Column("terms_sha256",sa.String(64),nullable=False,unique=True),
            sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
            sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
            sa.CheckConstraint("mandate_version >= 0 AND profile_version > 0",name="ck_sandbox_authorization_versions"))
    i=sa.inspect(op.get_bind())
    cols={c["name"]:c for c in i.get_columns(TABLE)}
    if (set(cols)!={"consent_id","mandate_version","profile_version","recorded_on","partial_amount_allowed",
                    "terms_sha256","created_at","updated_at"}
            or any(c["nullable"] for c in cols.values())
            or i.get_pk_constraint(TABLE)["constrained_columns"]!=["consent_id"]
            or ("terms_sha256",) not in {tuple(c["column_names"]) for c in i.get_unique_constraints(TABLE)}
            or "ck_sandbox_authorization_versions" not in {c["name"] for c in i.get_check_constraints(TABLE)}
            or not any(c["constrained_columns"]==["consent_id"] and c["referred_table"]=="card_consents"
                and c["referred_columns"]==["id"] and c.get("options",{}).get("ondelete")=="RESTRICT"
                for c in i.get_foreign_keys(TABLE))):
        raise RuntimeError("Incompatible sandbox authorization schema")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM "+TABLE)):
        raise RuntimeError("Refusing to discard sandbox authorization history")
    op.drop_table(TABLE)
