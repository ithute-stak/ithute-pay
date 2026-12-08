"""Read-only direct M-PESA commission estimates and local ledger reconciliation.

Never treats historical accruals as an outstanding payable or authorizes B2B.
"""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models import (
    JournalEntry, JournalLine, LedgerAccount, MerchantCommercialAgreement,
    PaymentIntent, ProviderTransaction, Reversal, TenantMerchantContract,
)
from services.mpesa_pass_through_quotes import Rate
from services.mpesa_pass_through_lifecycle import TransactionError

LIMIT = 500


def commission_quote(db: Session, merchant_id: str, direction: str, amount_minor: int) -> dict:
    now = datetime.now(timezone.utc)
    contract = db.scalar(select(TenantMerchantContract).where(
        TenantMerchantContract.tenant_merchant_id == merchant_id,
        TenantMerchantContract.custody_mode == "own_shortcode",
        TenantMerchantContract.status == "approved",
        TenantMerchantContract.kyc_status == "verified",
        (TenantMerchantContract.effective_at.is_(None) | (TenantMerchantContract.effective_at <= now)),
        (TenantMerchantContract.expires_at.is_(None) | (TenantMerchantContract.expires_at > now)),
    ))
    agreements = db.scalars(select(MerchantCommercialAgreement).where(
        MerchantCommercialAgreement.merchant_id == merchant_id,
        MerchantCommercialAgreement.status == "approved",
        MerchantCommercialAgreement.currency == "LSL",
        MerchantCommercialAgreement.effective_at <= now,
    ).limit(2)).all()
    if not contract or len(agreements) != 1:
        raise TransactionError("Verified company and exactly one effective approved agreement required")
    if direction not in ("incoming", "outgoing") or type(amount_minor) is not int or not 1 <= amount_minor <= 100_000_000_000:
        raise TransactionError("Invalid commission estimate")
    a = agreements[0]
    try:
        rate = Rate(percent=a.inbound_percentage_fee if direction == "incoming" else a.outbound_percentage_fee,
                    fixed=a.inbound_fixed_fee if direction == "incoming" else a.outbound_fixed_fee)
    except ValueError:
        raise TransactionError("Invalid approved commercial rates") from None
    commission = int(rate.calculate(Decimal(amount_minor) / 100) * 100)
    if commission > 100_000_000_000:
        raise TransactionError("Estimated fee exceeds supported reporting limit")
    return {
        "currency": "LSL", "direction": direction, "principal_minor": amount_minor,
        "commission_minor": commission,
        "agreement_version": a.version, "provider_cost_payer": a.provider_cost_payer,
        "provider_cost_minor": None, "estimate_only": True, "live_execution_authorized": False,
    }


def _fee(db, tx, source_type, source_id, reversal=False):
    """Return exact canonical two-line fee journal, never infer absence as zero."""
    journals = db.scalars(select(JournalEntry).where(
        JournalEntry.source_type == source_type, JournalEntry.source_id == source_id,
    ).limit(2)).all()
    if len(journals) != 1:
        return None
    j = journals[0]
    prefix = "reversal" if reversal else "provider"
    if (j.reference != f"{prefix}:{source_id}" or j.status != "posted"
            or j.reversed_entry_id is not None or j.merchant_id != tx.merchant_id
            or j.application_id != tx.application_id):
        return None
    if db.scalar(select(JournalEntry.id).where(JournalEntry.reversed_entry_id == j.id).limit(1)):
        return None
    lines = db.execute(select(JournalLine, LedgerAccount).join(
        LedgerAccount, LedgerAccount.id == JournalLine.account_id,
    ).where(JournalLine.journal_entry_id == j.id).limit(3)).all()
    amounts = {}
    for line, account in lines:
        if (line.merchant_id != tx.merchant_id or account.merchant_id != tx.merchant_id
                or line.currency != "LSL" or account.currency != "LSL"
                or account.code in amounts or not account.system_account):
            return None
        if account.code == "1020" and account.account_type == "asset":
            value, other = (line.credit, line.debit) if reversal else (line.debit, line.credit)
        elif account.code == "4000" and account.account_type == "revenue":
            value, other = (line.debit, line.credit) if reversal else (line.credit, line.debit)
        else:
            return None
        if value <= 0 or other != 0:
            return None
        amounts[account.code] = value
    if len(amounts) != 2 or amounts["1020"] != amounts["4000"]:
        return None
    return int(amounts["1020"] * 100)


def reconcile_collections(db: Session, merchant_id: str, application_id: str,
                          start_date: date, end_date: date) -> dict:
    if not 0 <= (end_date - start_date).days <= 30 or end_date == date.max or start_date.year < 2000:
        raise TransactionError("Select a date range of up to 31 days")
    zone = ZoneInfo("Africa/Maseru")
    start = datetime.combine(start_date, time.min, zone).astimezone(timezone.utc)
    stop = datetime.combine(end_date + timedelta(days=1), time.min, zone).astimezone(timezone.utc)
    scope = (
        ProviderTransaction.merchant_id == merchant_id,
        ProviderTransaction.application_id == application_id,
        ProviderTransaction.provider == "mpesa", ProviderTransaction.direction == "inbound",
        ProviderTransaction.resource_type == "payment_intent", ProviderTransaction.status == "succeeded",
    )
    pairs = db.execute(select(ProviderTransaction, PaymentIntent).join(
        PaymentIntent, PaymentIntent.id == ProviderTransaction.resource_id,
    ).where(*scope, PaymentIntent.merchant_id == merchant_id,
            PaymentIntent.application_id == application_id,
            PaymentIntent.metadata_json["settlement_mode"].as_string() == "provider_direct",
            ProviderTransaction.confirmed_at >= start, ProviderTransaction.confirmed_at < stop,
    ).order_by(ProviderTransaction.confirmed_at, ProviderTransaction.id).limit(LIMIT + 1)).all()
    if len(pairs) > LIMIT:
        raise TransactionError("More than 500 collections; select a smaller date range")
    rows = []
    for tx, payment in pairs:
        issues = []
        gross = int(tx.amount * 100)
        if (gross <= 0 or tx.currency != "LSL" or payment.currency != "LSL"
                or payment.amount != tx.amount or payment.provider != "mpesa"
                or payment.status not in ("succeeded", "reversed", "partially_reversed")
                or not str((payment.metadata_json or {}).get("business_shortcode") or "").strip()
                or not tx.provider_transaction_id):
            issues.append("collection_identity_or_amount_mismatch")
        duplicates = db.scalars(select(ProviderTransaction.id).where(
            *scope, ProviderTransaction.id != tx.id,
            (ProviderTransaction.resource_id == payment.id)
            | (ProviderTransaction.provider_transaction_id == tx.provider_transaction_id),
        ).limit(1)).first()
        if duplicates:
            issues.append("duplicate_collection")
        fee = _fee(db, tx, "provider_transaction", tx.id)
        if fee is None:
            issues.append("missing_or_invalid_fee_journal")
        refunds = 0
        reversals = db.scalars(select(Reversal).where(
            Reversal.provider_transaction_id == tx.id,
        ).limit(101)).all()
        if len(reversals) > 100:
            raise TransactionError("Collection has too many reversal records for automatic reconciliation")
        reversed_principal = Decimal("0")
        reversal_ids = set()
        for reversal in reversals:
            if reversal.merchant_id != merchant_id or reversal.application_id != application_id:
                issues.append("reversal_scope_mismatch")
                continue
            if reversal.status in ("failed", "cancelled"):
                continue
            if reversal.status != "succeeded":
                issues.append("unresolved_reversal")
                continue
            amount = reversal.amount if reversal.amount is not None else tx.amount
            if (amount <= 0 or not reversal.provider_reversal_transaction_id
                    or reversal.provider_reversal_transaction_id in reversal_ids):
                issues.append("reversal_identity_or_amount_mismatch")
                continue
            reversal_ids.add(reversal.provider_reversal_transaction_id)
            reversed_principal += amount
            credit = _fee(db, tx, "reversal", reversal.id, reversal=True)
            if credit is None:
                issues.append("missing_or_invalid_reversal_fee_journal")
            else:
                refunds += credit
        if (reversed_principal > tx.amount or (fee is not None and refunds > fee)
                or ((tx.reversed or payment.status == "reversed") and reversed_principal != tx.amount)
                or (payment.status == "partially_reversed" and not 0 < reversed_principal < tx.amount)
                or (payment.status == "succeeded" and reversed_principal != 0)):
            issues.append("reversal_totals_mismatch")
        rows.append({"payment_id": payment.public_id, "gross_minor": gross,
                     "posted_fee_minor": fee, "posted_fee_refund_minor": refunds,
                     "net_recorded_minor": fee - refunds if not issues and fee is not None else None,
                     "issues": sorted(set(issues))})
    for row in rows:
        if any(value is not None and abs(value) > 100_000_000_000 for key, value in row.items() if key.endswith("_minor")):
            raise TransactionError("Collection exceeds supported reporting limit")
    verified = [r for r in rows if not r["issues"]]
    net = sum(r["net_recorded_minor"] for r in verified)
    return {
        "merchant_id": merchant_id, "application_id": application_id,
        "start_date": start_date.isoformat(), "end_date": end_date.isoformat(),
        "timezone": "Africa/Maseru", "currency": "LSL", "rows": rows,
        "review_count": len(rows) - len(verified),
        "matched_gross_minor": sum(r["gross_minor"] for r in verified),
        "matched_fee_minor": sum(r["posted_fee_minor"] for r in verified),
        "matched_refund_minor": sum(r["posted_fee_refund_minor"] for r in verified),
        "matched_net_recorded_minor": net,
        "instruction_draft": ({"direction": "company_to_master", "purpose": "commission_payment",
                               "amount_minor": net,
                               "source_reference": f"COMM-{application_id}-{start_date:%Y%m%d}-{end_date:%Y%m%d}"}
                              if rows and len(verified) == len(rows) and 0 < net <= 100_000_000_000 else None),
        "payable_verified": False, "provider_payment_verified": False,
        "live_execution_authorized": False, "money_moved": False,
        "scope_note": "Confirmed direct C2B collections in the selected period; includes currently recorded reversals. Local accruals only, not outstanding balances or provider evidence.",
    }
