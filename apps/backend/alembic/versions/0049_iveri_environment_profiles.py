"""Encrypted staging for acquirer configuration; never enables dispatch."""
from alembic import op
import sqlalchemy as sa

revision="0049_iveri_environment_profiles"
down_revision="0048_iveri_provider_isolation"
branch_labels=None
depends_on=None
TABLE="iveri_environment_profiles"

def upgrade():
    if not sa.inspect(op.get_bind()).has_table(TABLE):
        op.create_table(TABLE,
            sa.Column("application_id",sa.String(36),sa.ForeignKey("applications.id",ondelete="RESTRICT"),primary_key=True),
            sa.Column("environment",sa.String(16),nullable=False),
            sa.Column("ciphertext",sa.Text(),nullable=False),
            sa.Column("version",sa.Integer(),nullable=False),
            sa.Column("state",sa.String(16),nullable=False),
            sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
            sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
            sa.CheckConstraint("environment IN ('sandbox','production')",name="ck_iveri_profile_environment"),
            sa.CheckConstraint("version > 0 AND ((state = 'staged' AND ciphertext <> '') OR (state = 'revoked' AND ciphertext = ''))",name="ck_iveri_profile_staged"))
    i=sa.inspect(op.get_bind())
    cols={c["name"]:c for c in i.get_columns(TABLE)}
    if (set(cols)!={"application_id","environment","ciphertext","version","state","created_at","updated_at"}
            or any(c["nullable"] for c in cols.values())
            or i.get_pk_constraint(TABLE)["constrained_columns"]!=["application_id"]
            or not {"ck_iveri_profile_environment","ck_iveri_profile_staged"}<={x["name"] for x in i.get_check_constraints(TABLE)}
            or not any(x["constrained_columns"]==["application_id"] and x["referred_table"]=="applications" and x["referred_columns"]==["id"] for x in i.get_foreign_keys(TABLE))):
        raise RuntimeError("Incompatible staged environment profile schema")

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM "+TABLE)):
        raise RuntimeError("Refusing to discard provisioned environment profiles")
    op.drop_table(TABLE)
