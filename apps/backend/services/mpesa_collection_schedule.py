"""Bounded, read-only discovery of synthetic company M-PESA collection dates.

No timer, task enqueue, provider request, reservation, or financial execution.
Every observation requires fresh evidence again at any future execution decision.
"""
from datetime import date, timedelta
from uuid import UUID

from sqlalchemy import String, cast, select

from database.models import Mandate, MandateCharge, PaymentCustomer
from database.schemas.collections import LoanRepaymentPreview
from services.collection_contract import preview_loan_repayment
from services.lender_repayment_snapshots import latest_snapshot
from services.mpesa_loan_collection_preview import _company_context, _fixture_terms, _loan_conflict


def discover_schedule(db, *, merchant_id, application_id, today, horizon_days=7,
                      limit=50, after=None):
    if (type(today) is not date or type(horizon_days) is not int or not 0 <= horizon_days <= 31
            or type(limit) is not int or not 1 <= limit <= 50
            or (after is not None and type(after) is not UUID)):
        raise ValueError("Invalid collection schedule bounds")
    profile, shortcode = _company_context(db, merchant_id=merchant_id, application_id=application_id)
    query = select(Mandate).where(
        Mandate.merchant_id == merchant_id, Mandate.application_id == application_id,
        Mandate.provider == "mpesa",
        cast(Mandate.metadata_json["synthetic_loan_collection"]["synthetic_only"].as_string(), String).in_(("true", "1")))
    if after is not None:
        query = query.where(Mandate.id > str(after))
    # Bound candidate scanning. Python requires the actual boolean True;
    # the SQL text comparison merely filters out ordinary mandates.
    rows = db.scalars(query.order_by(Mandate.id).limit(limit+1)).all()
    results = []
    for mandate in rows[:limit]:
        metadata = mandate.metadata_json
        fixture = metadata.get("synthetic_loan_collection") if isinstance(metadata, dict) else None
        if not isinstance(fixture, dict) or fixture.get("synthetic_only") is not True:
            continue
        result = {"mandate_id": mandate.id, "outcome": "snapshot_unavailable",
                  "scheduled_on": None, "estimated_minor": 0,
                  "next_action": "refresh_lender_snapshot", "retry_authorized": False}
        results.append(result)
        try:
            loan = str(UUID(fixture["loan_reference"]))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        snapshot = latest_snapshot(db, merchant_id=merchant_id, application_id=application_id,
                                   loan_reference=loan, today=today)
        if snapshot is None or not snapshot["current_business_date"]:
            continue
        customer = db.scalar(select(PaymentCustomer.id).where(
            PaymentCustomer.id == snapshot["customer_id"],
            PaymentCustomer.application_id == application_id, PaymentCustomer.state == "active"))
        due = date.fromisoformat(snapshot["due_on"])
        terms = _fixture_terms(mandate, snapshot, profile, shortcode, due) if customer else None
        if terms is None:
            result.update(outcome="mandate_unavailable", next_action="review_mandate")
            continue
        result.update(loan_reference=loan, installment_reference=snapshot["installment_reference"],
                      due_on=due.isoformat(), snapshot_version=snapshot["version"],
                      snapshot_fingerprint=snapshot["fingerprint"])
        conflict = _loan_conflict(db, application_id=application_id, merchant_id=merchant_id,
                                  mandate=mandate, snapshot=snapshot)
        if conflict:
            result.update(outcome=conflict, next_action="manual_reconciliation")
            continue
        prior = db.scalar(select(MandateCharge.id).where(
            MandateCharge.mandate_id == mandate.id).limit(1))
        if prior:
            result.update(outcome="reconcile_original", next_action="manual_reconciliation")
            continue
        if not snapshot["installment_remaining_minor"]:
            result.update(outcome="nothing_due", next_action="none")
            continue
        if due < today:
            result.update(outcome="missed_due_date", next_action="review_new_lender_snapshot")
            continue
        if due > today + timedelta(days=horizon_days):
            result.update(outcome="outside_horizon", next_action="refresh_on_due_date")
            continue
        maximum, remaining, partial = terms
        contract = LoanRepaymentPreview(
            loan_reference=loan, installment_reference=snapshot["installment_reference"],
            snapshot_version=snapshot["version"], outstanding_minor=snapshot["outstanding_minor"],
            installment_remaining_minor=snapshot["installment_remaining_minor"],
            requested_minor=snapshot["installment_remaining_minor"],
            mandate_maximum_minor=maximum, mandate_remaining_minor=remaining,
            partial_amount_allowed=partial, prior_attempt="none", mandate_state="active",
            due_on=due.isoformat(), confirm_synthetic_only=True)
        # Evaluate against the target date for a hypothetical calendar entry,
        # not an assertion that the future balance or mandate will be valid.
        planned = preview_loan_repayment(contract, merchant_id=merchant_id,
                                         application_id=application_id, today=due)
        if not planned["planned_minor"]:
            result.update(outcome=planned["outcome"], next_action="review_mandate")
            continue
        result.update(outcome="due_today" if due == today else "future_revalidation_required",
                      scheduled_on=due.isoformat(), estimated_minor=planned["planned_minor"],
                      next_action="refresh_and_preview_on_due_date")
    results.sort(key=lambda item: (item["scheduled_on"] is None, item["scheduled_on"] or "", item["mandate_id"]))
    return {"source": "offline_company_collection_schedule", "as_of": today.isoformat(),
            "currency": "LSL", "horizon_days": horizon_days, "scanned_count": min(limit,len(rows)),
            "next_cursor": rows[limit-1].id if len(rows) > limit else None, "items": results,
            "due_today_count": sum(r["outcome"] == "due_today" for r in results),
            "future_count": sum(r["outcome"] == "future_revalidation_required" for r in results),
            "manual_reconciliation_count": sum(r["next_action"] == "manual_reconciliation" for r in results),
            "scheduled_job_created": False, "provider_certified": False, "mandate_verified": False,
            "balance_verified": False, "retry_authorized": False, "idempotency_reserved": False,
            "dispatch_enabled": False, "posting_enabled": False, "execution_authorized": False}
