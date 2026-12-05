"""Bridge normalized settlement fixtures to isolated accounting, never the ledger.

A clean comparison is not verified bank evidence. No caller assertion, fixture
digest, or replay result can authorize financial posting.
"""
import hashlib
import json

from .accounting_lifecycle import Event, replay
from .settlement_reconciliation import assess_direct_settlement

BLOCKERS = (
    "nedbank_certification_required",
    "independent_transaction_evidence_required",
    "authenticated_bank_settlement_required",
    "approved_merchant_agreement_required",
    "production_activation_required",
)


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
        allow_nan=False).encode("utf-8")).hexdigest()


def prepare_fixture(*, merchant_id, application_id, acquirer, merchant_usn, cycle,
                    expected, reported, deposits):
    """Recompute the comparison from typed rows; never trust a supplied verdict.

    Stable, scope-specific synthetic identities permit repeatable previews, not
    persistent idempotency. The snapshot digest binds all normalized evidence.
    CSV rows contain no operation, refund, void or fee receipt evidence; only
    hypothetical card-collection commission accrual is modeled here.
    """
    if not isinstance(application_id, str) or not application_id:
        raise ValueError("Application scope required")
    terms = dict(merchant_id=merchant_id, acquirer=acquirer, merchant_usn=merchant_usn, cycle=cycle)
    result = assess_direct_settlement(**terms, expected=expected, reported=reported, deposits=deposits)
    def rows(items):
        return sorted((x.recon_reference, int(x.gross*100), int(x.provider_cost*100)) for x in items)
    scope = {**terms, "application_id": application_id}
    evidence = {"scope": scope, "currency": "LSL", "expected": rows(expected),
        "reported": rows(reported), "deposits": sorted((x.deposit_reference, int(x.amount*100)) for x in deposits)}
    response = {"schema_version": 1, "source": "offline_posting_rehearsal",
        "currency": "LSL", "pricing": "default_card_collection_fixture",
        "evidence_sha256": _digest(evidence), "status": "blocked",
        "blockers": list(BLOCKERS), "accounting": None,
        "posting_enabled": False, "execution_authorized": False,
        "settlement_verified": False, "persisted": False}
    if result["outcome"] != "matched_fixture":
        response["blockers"].append("settlement_discrepancy")
        return response
    events = []
    for reference, gross, cost in rows(expected):
        identity = _digest({"scope": scope, "recon_reference": reference})[:40]
        events.append(Event("synthetic-event-"+identity, "collection", "synthetic-"+identity, gross, cost))
    try:
        report = replay(tuple(events))
    except ValueError:
        response["blockers"].append("accounting_preview_unavailable")
        return response
    response["status"] = "preview_available"
    response["accounting"] = report
    return response
