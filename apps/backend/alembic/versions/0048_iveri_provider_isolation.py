"""Keep iVeri configuration non-executable at the database boundary."""
from alembic import op
import sqlalchemy as sa

revision="0048_iveri_provider_isolation"
down_revision="0047_iveri_rehearsal_records"
branch_labels=None
depends_on=None
RULES={
    "provider_configurations":("ck_iveri_application_isolation","lower(trim(provider)) <> 'iveri' OR (provider = 'iveri' AND application_id IS NOT NULL AND environment = 'sandbox' AND mode = 'disabled' AND enabled = false)"),
    "gateway_provider_configurations":("ck_iveri_gateway_isolation","lower(trim(provider)) <> 'iveri' OR (provider = 'iveri' AND environment = 'sandbox' AND mode = 'disabled' AND enabled = false AND active = false)"),
}


def upgrade():
    bind=op.get_bind()
    # Fail closed before DDL. Never rewrite provider settings during migration.
    for table,(name,rule) in RULES.items():
        if bind.scalar(sa.text("SELECT COUNT(*) FROM "+table+" WHERE NOT ("+rule+")")):
            raise RuntimeError("Unsafe iVeri configuration requires explicit remediation before migration")
    for table,(name,rule) in RULES.items():
        # Bootstrap may already have created current ORM constraints. Recreate
        # the named rule to validate its actual expression, not just its name.
        existing={x["name"] for x in sa.inspect(bind).get_check_constraints(table)}
        with op.batch_alter_table(table) as batch:
            if name in existing:
                batch.drop_constraint(name,type_="check")
            batch.create_check_constraint(name,rule)


def downgrade():
    for table,(name,_) in RULES.items():
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(name,type_="check")
