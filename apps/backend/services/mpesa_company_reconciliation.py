"""Read-only company M-PESA reconciliation dashboard.

Recorded evidence is not provider attestation. Never query, retry, settle,
post journals or claim an external wallet balance from these local rows.
"""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from database.models import (
    Application, Merchant, PaymentIntent, Payout, ProviderTransaction, ReconciliationItem,
    Reversal, TenantProviderAccount, Transfer,
)
from services.mpesa_direct_commission import reconcile_collections
from services.mpesa_pass_through_lifecycle import TransactionError

LIMIT = 500
RESOURCE = {"payment_intent": (PaymentIntent, "inbound"), "payout": (Payout, "outbound"),
            "transfer": (Transfer, "outbound")}


def _window(start_date, end_date):
    if not 0 <= (end_date - start_date).days <= 30 or start_date.year < 2000 or end_date == date.max:
        raise TransactionError("Select up to 31 days")
    zone = ZoneInfo("Africa/Maseru")
    return (datetime.combine(start_date, time.min, zone).astimezone(timezone.utc),
            datetime.combine(end_date + timedelta(days=1), time.min, zone).astimezone(timezone.utc))


def _assessment(db, tx, app_environment):
    issues = []
    model, direction = RESOURCE[tx.resource_type]
    resource = db.get(model, tx.resource_id)
    # Never project a foreign resource's identifiers, status or metadata.
    if (not resource or resource.merchant_id != tx.merchant_id or resource.application_id != tx.application_id):
        issues.append("resource_scope_or_identity_mismatch")
        resource = None
    elif (resource.amount != tx.amount or resource.currency != tx.currency
          or resource.provider != "mpesa" or tx.direction != direction):
        issues.append("resource_amount_currency_or_route_mismatch")
    if tx.amount <= 0 or tx.currency != "LSL":
        issues.append("unsupported_amount_or_currency")
    if tx.status == "succeeded":
        if not tx.confirmed_at or not tx.provider_transaction_id:
            issues.append("missing_terminal_identity")
        if resource and resource.status != "succeeded":
            # A reversal must separately reconcile; no gross success total.
            issues.append("resource_terminal_status_mismatch")
    elif tx.status == "failed":
        issues.append("failed_requires_review")
        if resource and resource.status != "failed":
            issues.append("resource_terminal_status_mismatch")
    else:
        issues.append("unresolved_local_status")
    if tx.reversed or db.scalar(select(Reversal.id).where(
        Reversal.provider_transaction_id == tx.id,
        Reversal.status.not_in(("failed", "cancelled")),
    ).limit(1)):
        issues.append("reversal_requires_review")

    # An explicit gateway binding is mandatory. Unbound statements are not
    # attributed by provider reference alone (IDs may repeat across companies).
    evidence = db.scalars(select(ReconciliationItem).where(
        ReconciliationItem.merchant_id == tx.merchant_id,
        ReconciliationItem.provider == "mpesa",
        ReconciliationItem.gateway_transaction_id == tx.id,
    ).limit(2)).all()
    if not evidence:
        issues.append("no_linked_statement")
    elif len(evidence) != 1:
        issues.append("ambiguous_linked_statements")
    else:
        item = evidence[0]
        if (not tx.provider_transaction_id or item.provider_transaction_id != tx.provider_transaction_id
                or item.currency != tx.currency or item.expected_amount != tx.amount
                or item.provider_amount != tx.amount or item.status != "matched"):
            issues.append("statement_identity_amount_or_status_mismatch")
    # Duplicate provider identity or resource in this company/environment,
    # even outside the window or application, must not inflate totals.
    identity = (ProviderTransaction.resource_type == tx.resource_type) & (
        ProviderTransaction.resource_id == tx.resource_id)
    if tx.provider_transaction_id:
        identity = or_(identity, ProviderTransaction.provider_transaction_id == tx.provider_transaction_id)
    if db.scalar(select(ProviderTransaction.id).join(
        Application, Application.id == ProviderTransaction.application_id,
    ).where(
        ProviderTransaction.merchant_id == tx.merchant_id,
        Application.merchant_id == tx.merchant_id,
        Application.environment == app_environment,
        ProviderTransaction.provider == "mpesa",
        ProviderTransaction.id != tx.id, identity,
    ).limit(1)):
        issues.append("duplicate_local_transaction_identity")

    recovery = "review_recorded_evidence"
    if "unresolved_local_status" in issues:
        recovery = "investigate_original_reference_never_resend"
    elif "failed_requires_review" in issues:
        recovery = "review_failure_no_automatic_retry"
    elif issues:
        recovery = "manual_discrepancy_review"
    return {"transaction_id": tx.id, "resource_type": tx.resource_type,
            "resource_public_id": resource.public_id if resource else None,
            "local_status": tx.status, "amount": str(tx.amount), "currency": tx.currency,
            "direction": tx.direction, "local_statement_matched": not issues,
            "findings": sorted(set(issues)), "recommended_action": recovery,
            "provider_verified": False, "automatic_retry_authorized": False}


def report(db: Session, *, merchant_id: str, application_id: str,
           start_date: date, end_date: date) -> dict:
    app = db.get(Application, application_id)
    merchant = db.get(Merchant, merchant_id)
    if not app or not merchant or app.merchant_id != merchant_id or app.environment not in ("test", "live"):
        raise TransactionError("Application outside company scope")
    start, stop = _window(start_date, end_date)
    environment = "sandbox" if app.environment == "test" else "production"
    txs = db.scalars(select(ProviderTransaction).where(
        ProviderTransaction.merchant_id == merchant_id,
        ProviderTransaction.application_id == application_id,
        ProviderTransaction.provider == "mpesa",
        ProviderTransaction.resource_type.in_(tuple(RESOURCE)),
        ProviderTransaction.created_at >= start, ProviderTransaction.created_at < stop,
    ).order_by(ProviderTransaction.created_at, ProviderTransaction.id).limit(LIMIT+1)).all()
    if len(txs) > LIMIT:
        raise TransactionError("More than 500 transactions; select a smaller date range")
    rows = [_assessment(db, tx, app.environment) for tx in txs]
    matched = [row for row in rows if row["local_statement_matched"]]
    # Do not sum disputed, reversed or pending transactions. Figures below
    # are gross matching local data, not wallet movements or net balances.
    totals = {kind: str(sum((Decimal(row["amount"]) for row in matched
                            if row["resource_type"] == kind), Decimal("0.00")))
              for kind in RESOURCE}
    accounts = db.scalars(select(TenantProviderAccount).where(
        TenantProviderAccount.merchant_id == merchant_id,
        TenantProviderAccount.provider == "mpesa",
        TenantProviderAccount.environment == environment,
    ).order_by(TenantProviderAccount.id).limit(101)).all()
    if len(accounts) > 100:
        raise TransactionError("Too many wallet records; manual account review required")
    commission = reconcile_collections(db, merchant_id, application_id, start_date, end_date)
    return {
        "merchant_id": merchant_id, "application_id": application_id, "environment": environment,
        "start_date": start_date.isoformat(), "end_date": end_date.isoformat(),
        "timezone": "Africa/Maseru", "currency": "LSL", "rows": rows,
        "transaction_count": len(rows), "locally_matched_count": len(matched),
        "manual_review_count": len(rows)-len(matched), "local_matched_gross": totals,
        "wallet_accounts": [{"shortcode": account.shortcode, "ownership_status": account.ownership_status,
                             "enabled": account.enabled, "provider_balance": None,
                             "balance_verified": False} for account in accounts],
        "wallet_balance_verified": False, "wallet_reconciliation_status": "provider_statement_required",
        "commission": {"matched_accrual_minor": commission["matched_fee_minor"],
                       "matched_refund_minor": commission["matched_refund_minor"],
                       "net_recorded_minor": commission["matched_net_recorded_minor"],
                       "review_count": commission["review_count"],
                       "outstanding_payable_minor": None, "payable_verified": False},
        "provider_attestation_verified": False, "read_only": True,
        "automatic_retry_authorized": False, "live_execution_authorized": False,
        "scope_note": ("Transactions created in the period; commission collections confirmed in the period. "
                       "Existing local evidence only. No provider query, wallet balance or payment verification."),
    }
