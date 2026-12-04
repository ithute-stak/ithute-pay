"""Administrative rehearsal preparation; caller owns transaction."""
from decimal import Decimal
from .agreement_store import freeze_approved_test_pricing
from .attempts import reserve_attempt
from .pricing_store import frozen_preview
from .pricing import _money
from .journal_preparation import prepare_journal


def prepare_test_attempt(db, *, merchant_id, application_id, draft_id,
                         estimated_provider_cost: Decimal):
    cost = _money(estimated_provider_cost)
    scope = dict(merchant_id=merchant_id, application_id=application_id, draft_id=draft_id)
    # Lock order: merchant, draft, configuration. Keep both writes atomic.
    with db.begin_nested():
        snapshot = freeze_approved_test_pricing(db, **scope, provider_cost=cost)
        if snapshot.provider_cost_minor != int(cost * 100):
            raise ValueError("Existing snapshot has different estimated cost")
        attempt = reserve_attempt(db, **scope)
        preview = frozen_preview(db, **scope)
        journal = prepare_journal(db, **scope)
    return {**journal,"draft_id":draft_id,"attempt_id":attempt.id,
            "agreement_version":snapshot.agreement_version,
            "commission":format(Decimal(snapshot.commission_minor)/100,".2f"),
            "estimated_provider_cost":format(cost,".2f"),
            "currency":"LSL","dispatch_enabled":False,"posting_enabled":False,
            "journal_preview":[{"account":line.account,"debit":format(line.debit,".2f"),
                                "credit":format(line.credit,".2f")} for line in preview.lines]}
