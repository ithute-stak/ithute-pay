"""Non-posting journal preparation records."""
from alembic import op
import sqlalchemy as sa

revision = "0029_iveri_journal_prep"
down_revision = "0028_iveri_certification"
branch_labels = None
depends_on = None


def upgrade():
    t = "iveri_journal_preparations"
    i = sa.inspect(op.get_bind())
    targets = {"draft_id":"iveri_transaction_drafts","snapshot_id":"iveri_pricing_snapshots","attempt_id":"iveri_attempts"}
    checks = {"ck_iveri_journal_blocked":"state = 'blocked'","ck_iveri_journal_commission":"commission_minor >= 0"}
    if i.has_table(t):
        c = {x["name"]:x for x in i.get_columns(t)}
        if (set(c) != {"id",*targets,"fingerprint","commission_minor","state","created_at","updated_at"}
                or any(x["nullable"] for x in c.values())
                or i.get_pk_constraint(t)["constrained_columns"] != ["id"]
                or not isinstance(c["commission_minor"]["type"],sa.BigInteger)
                or not all(any(x["column_names"] == [k] for x in i.get_unique_constraints(t)) for k in targets)
                or not all(any(x["constrained_columns"] == [k] and x["referred_table"] == v and x["referred_columns"] == ["id"] for x in i.get_foreign_keys(t)) for k,v in targets.items())
                or not set(checks) <= {x["name"] for x in i.get_check_constraints(t)}):
            raise RuntimeError("Incompatible journal preparation schema")
        return
    op.create_table(t,sa.Column("id",sa.String(36),primary_key=True),
        *(sa.Column(k,sa.String(36),sa.ForeignKey(v+".id"),nullable=False,unique=True) for k,v in targets.items()),
        sa.Column("fingerprint",sa.String(64),nullable=False),
        sa.Column("commission_minor",sa.BigInteger(),nullable=False),
        sa.Column("state",sa.String(24),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
        *(sa.CheckConstraint(v,name=k) for k,v in checks.items()))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM iveri_journal_preparations")):
        raise RuntimeError("Refusing to erase journal preparation history")
    op.drop_table("iveri_journal_preparations")
