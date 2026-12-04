"""Durable one-shot simulated financial command claims."""
from alembic import op
import sqlalchemy as sa

revision="0052_iveri_command_claims"
down_revision="0051_loan_hold_events"
branch_labels=None
depends_on=None
TABLE="iveri_command_claims"

def upgrade():
    if not sa.inspect(op.get_bind()).has_table(TABLE):
        op.create_table(TABLE,
            sa.Column("attempt_id",sa.String(36),sa.ForeignKey("iveri_attempts.id",ondelete="RESTRICT"),primary_key=True),
            sa.Column("packet_sha256",sa.String(64),nullable=False,unique=True),
            sa.Column("claim_id",sa.String(36),nullable=False,unique=True),
            sa.Column("source",sa.String(24),nullable=False),
            sa.Column("state",sa.String(24),nullable=False),
            sa.Column("outcome",sa.String(24),nullable=True),
            sa.Column("result_code",sa.String(3),nullable=True),
            sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
            sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
            sa.CheckConstraint("source = 'offline_fixture'",name="ck_iveri_command_claim_source"),
            sa.CheckConstraint("(state = 'claimed' AND outcome IS NULL AND result_code IS NULL) OR (state = 'observed' AND outcome IS NOT NULL AND outcome IN ('reported_approved','review_required','unknown','correlation_mismatch'))",name="ck_iveri_command_claim_state"))
    i=sa.inspect(op.get_bind())
    cols={c["name"]:c for c in i.get_columns(TABLE)}
    if (set(cols)!={"attempt_id","packet_sha256","claim_id","source","state","outcome","result_code","created_at","updated_at"}
            or any(c["nullable"]!=(k in {"outcome","result_code"}) for k,c in cols.items())
            or i.get_pk_constraint(TABLE)["constrained_columns"]!=["attempt_id"]
            or not {("packet_sha256",),("claim_id",)}<={tuple(x["column_names"]) for x in i.get_unique_constraints(TABLE)}
            or not {"ck_iveri_command_claim_source","ck_iveri_command_claim_state"}<={x["name"] for x in i.get_check_constraints(TABLE)}
            or not any(x["constrained_columns"]==["attempt_id"] and x["referred_table"]=="iveri_attempts"
                and x["referred_columns"]==["id"] for x in i.get_foreign_keys(TABLE))):
        raise RuntimeError("Incompatible command claim schema")

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM "+TABLE)):
        raise RuntimeError("Refusing to discard command claim evidence")
    op.drop_table(TABLE)
