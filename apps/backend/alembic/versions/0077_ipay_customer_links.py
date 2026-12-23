"""Verified customer identity links separate from lending and payment authority."""
from alembic import op
import sqlalchemy as sa

revision = "0077_ipay_customer_links"
down_revision = "0076_iveri_customer_cards"
branch_labels = None
depends_on = None


def upgrade():
    from database.models.customer_link import CustomerLink
    table = CustomerLink.__table__
    bind = op.get_bind()
    table.create(bind, checkfirst=True)
    constraints = {tuple(c["column_names"]) for c in sa.inspect(bind).get_unique_constraints(table.name)}
    if not {("customer_id",), ("application_id", "source", "company", "subject"),
            ("source", "company", "account"), ("source", "company", "borrower")} <= constraints:
        raise RuntimeError("Missing account ownership constraints")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM ipay_customer_links")):
        raise RuntimeError("Preserve verified customer links")
    op.drop_table("ipay_customer_links")
