"""Offline lifecycle evidence."""
from alembic import op
import sqlalchemy as sa

revision="0047_iveri_rehearsal_records"
down_revision="0046_iveri_billing_revisions"
branch_labels=None
depends_on=None
TABLE="iveri_rehearsal_records"
CHECKS={
    "ck_iveri_rehearsal_source":"source = 'offline_fixture'",
    "ck_iveri_rehearsal_observations":"debit_outcome IN ('unknown','reported_approved','review_required') AND status_outcome IN ('unknown','correlation_mismatch','review_required','unverified_reported_approval')",
    "ck_iveri_rehearsal_outcome":"(outcome = 'consistent_fixture_approval' AND debit_outcome = 'reported_approved' AND status_outcome = 'unverified_reported_approval') OR (outcome = 'ambiguous_debit_status_review' AND debit_outcome = 'unknown' AND status_outcome = 'unverified_reported_approval') OR (outcome = 'review_required' AND NOT (debit_outcome IN ('unknown','reported_approved') AND status_outcome = 'unverified_reported_approval'))"}
FKS={"attempt_id":"iveri_attempts","preparation_id":"iveri_journal_preparations"}

def upgrade():
    if not sa.inspect(op.get_bind()).has_table(TABLE):
        op.create_table(TABLE,
            *(sa.Column(k,sa.String(36),sa.ForeignKey(v+".id",ondelete="RESTRICT"),primary_key=k=="attempt_id",nullable=False) for k,v in FKS.items()),
            sa.Column("fingerprint",sa.String(64),nullable=False),
            sa.Column("debit_outcome",sa.String(32),nullable=False),
            sa.Column("status_outcome",sa.String(32),nullable=False),
            sa.Column("outcome",sa.String(40),nullable=False),
            sa.Column("source",sa.String(24),nullable=False),
            sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
            sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
            sa.UniqueConstraint("preparation_id"),
            *(sa.CheckConstraint(v,name=k) for k,v in CHECKS.items()))
    i=sa.inspect(op.get_bind())
    cols={c["name"]:c for c in i.get_columns(TABLE)}
    if (set(cols)!=set(FKS)|{"fingerprint","debit_outcome","status_outcome","outcome","source","created_at","updated_at"}
            or any(c["nullable"] for c in cols.values())
            or i.get_pk_constraint(TABLE)["constrained_columns"]!=["attempt_id"]
            or not any(c["column_names"]==["preparation_id"] for c in i.get_unique_constraints(TABLE))
            or not set(CHECKS)<={c["name"] for c in i.get_check_constraints(TABLE)}
            or not all(any(c["constrained_columns"]==[k] and c["referred_table"]==v and c["referred_columns"]==["id"] for c in i.get_foreign_keys(TABLE)) for k,v in FKS.items())):
        raise RuntimeError("Incompatible rehearsal record schema")

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM "+TABLE)):
        raise RuntimeError("Refusing to erase rehearsal history")
    op.drop_table(TABLE)
