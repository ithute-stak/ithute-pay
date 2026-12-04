"""Add non-billable billing revision identity."""
from alembic import op
import sqlalchemy as sa

revision="0046_iveri_billing_revisions"
down_revision="0045_iveri_billing_reviews"
branch_labels=None
depends_on=None
TABLE="iveri_billing_previews"
CHECK="(revision = 1 AND supersedes_id IS NULL) OR (revision BETWEEN 2 AND 100 AND supersedes_id IS NOT NULL AND supersedes_id <> id)"


def upgrade():
    i=sa.inspect(op.get_bind())
    cols={c["name"] for c in i.get_columns(TABLE)}
    if "revision" not in cols and "supersedes_id" not in cols:
        with op.batch_alter_table(TABLE) as batch:
            batch.add_column(sa.Column("revision",sa.Integer(),nullable=False,server_default="1"))
            batch.add_column(sa.Column("supersedes_id",sa.String(36),nullable=True))
            batch.drop_constraint("uq_iveri_billing_month",type_="unique")
            batch.create_unique_constraint("uq_iveri_billing_month_revision",["application_id","starts_on","revision"])
            batch.create_unique_constraint("uq_iveri_billing_predecessor",["supersedes_id"])
            batch.create_foreign_key("fk_iveri_billing_predecessor",TABLE,["supersedes_id"],["id"],ondelete="RESTRICT")
            batch.create_check_constraint("ck_iveri_billing_revision",CHECK)
    i=sa.inspect(op.get_bind())
    cols={c["name"]:c for c in i.get_columns(TABLE)}
    uniques=[x["column_names"] for x in i.get_unique_constraints(TABLE)]
    if ("revision" not in cols or "supersedes_id" not in cols or cols["revision"]["nullable"]
            or not cols["supersedes_id"]["nullable"]
            or ["application_id","starts_on","revision"] not in uniques or ["supersedes_id"] not in uniques
            or ["application_id","starts_on"] in uniques
            or "ck_iveri_billing_revision" not in {x["name"] for x in i.get_check_constraints(TABLE)}
            or not any(x["constrained_columns"]==["supersedes_id"] and x["referred_table"]==TABLE and x["referred_columns"]==["id"] for x in i.get_foreign_keys(TABLE))):
        raise RuntimeError("Incompatible billing revision schema")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM "+TABLE+" WHERE revision <> 1 OR supersedes_id IS NOT NULL")):
        raise RuntimeError("Refusing to erase billing correction history")
    with op.batch_alter_table(TABLE) as batch:
        batch.drop_constraint("ck_iveri_billing_revision",type_="check")
        batch.drop_constraint("fk_iveri_billing_predecessor",type_="foreignkey")
        batch.drop_constraint("uq_iveri_billing_predecessor",type_="unique")
        batch.drop_constraint("uq_iveri_billing_month_revision",type_="unique")
        batch.create_unique_constraint("uq_iveri_billing_month",["application_id","starts_on"])
        batch.drop_column("supersedes_id")
        batch.drop_column("revision")
