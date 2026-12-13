"""Scoped, read-only M-PESA lending payment planning.

No public checkout, payout, provider call, reservation or financial posting.
The lending system owns approval, balances, settlement and replacement-loan
calculations. Duplicate checks are observations, not transactional reservations.
"""
from datetime import date
import hashlib
import json
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select

from database.models import (
    Application, CardPaymentRequest, CheckoutSession, CollectionDraft,
    LendingMpesaRequest, MandateCharge, MpesaDirectDisbursementPlan, PaymentAuthorization,
    PaymentCustomer, PaymentIntent, PaymentLink, Payout,
)
from database.models.collection import LoanRepaymentHold
from services.lender_repayment_snapshots import latest_snapshot
from services.lending_company import utc
from services.mpesa_direct_b2b_preview import _company_profile, _profile_checks
from services.mpesa_direct_commission import commission_quote
from services.mpesa_direct_disbursement import preview as preview_disbursement
from services.mpesa_pass_through_lifecycle import TransactionError
from services.mpesa_pass_through_readiness import check_account_readiness

REFERENCE = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$"
FALSE_FLAGS = {
    "execution_authorized": False, "dispatch_enabled": False,
    "posting_enabled": False, "live_enabled": False, "money_moved": False,
    "provider_certified": False, "financial_evidence": False,
    "idempotency_reserved": False, "balance_verified": False,
}


class LendingPreflight(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    customer_id: UUID
    loan_reference: UUID
    reference: str = Field(pattern=REFERENCE)
    amount_minor: int = Field(gt=0, le=9999999999, strict=True)
    currency: Literal["LSL"] = "LSL"
    confirm_synthetic_only: Literal[True]

    @model_validator(mode="after")
    def nonzero(self):
        if not self.customer_id.int or not self.loan_reference.int:
            raise ValueError("Nonzero opaque identifiers required")
        return self


class DisbursementPreflight(LendingPreflight):
    purpose: Literal["new_loan", "top_up_cash"]


class CheckoutPreflight(LendingPreflight):
    purpose: Literal["installment", "partial_repayment", "early_settlement"]
    expected_snapshot_version: int = Field(gt=0, le=2147483647, strict=True)
    expected_snapshot_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    settlement_quote_reference: UUID | None = None
    settlement_quote_amount_minor: int | None = Field(default=None, gt=0, le=9999999999, strict=True)

    @model_validator(mode="after")
    def quote_terms(self):
        if self.purpose == "early_settlement":
            if (not self.settlement_quote_reference or not self.settlement_quote_reference.int
                    or self.settlement_quote_amount_minor != self.amount_minor):
                raise ValueError("Exact lender-issued settlement quote required")
        elif self.settlement_quote_reference is not None or self.settlement_quote_amount_minor is not None:
            raise ValueError("Settlement quote applies only to early settlement")
        return self


def _customer(db, application_id, customer_id):
    row = db.scalar(select(PaymentCustomer.id).where(
        PaymentCustomer.application_id == application_id,
        PaymentCustomer.id == str(customer_id), PaymentCustomer.state == "active"))
    if row is None:
        raise ValueError("Unavailable customer")


def _existing_reference(db, merchant_id, reference, exclude_request_id=None):
    """Check exact normalized references across company's test applications/rails.

    Any match needs investigation, regardless of local terminal status. No
    foreign resource IDs or personal information are returned.
    """
    for model in (PaymentIntent, PaymentAuthorization, MandateCharge, CheckoutSession,
                  PaymentLink, Payout, CollectionDraft, CardPaymentRequest):
        query = select(model.id).join(Application, Application.id == model.application_id).where(
            Application.merchant_id == merchant_id, Application.environment == "test",
            func.upper(func.trim(model.reference)) == reference)
        # Check both ownership columns where present: inconsistencies are
        # themselves blockers, so the trusted application join is authoritative.
        if db.scalar(query.limit(1)) is not None:
            return True
    requests = select(LendingMpesaRequest.id).where(
        LendingMpesaRequest.merchant_id == merchant_id,
        LendingMpesaRequest.reference == reference)
    if exclude_request_id is not None:
        requests = requests.where(LendingMpesaRequest.id != exclude_request_id)
    if db.scalar(requests.limit(1)) is not None:
        return True
    return db.scalar(select(MpesaDirectDisbursementPlan.id).where(
        MpesaDirectDisbursementPlan.company_id == merchant_id,
        MpesaDirectDisbursementPlan.environment == "sandbox",
        MpesaDirectDisbursementPlan.source_reference == reference).limit(1)) is not None


def _open_request_exists(db, merchant_id, loan_reference, exclude_request_id=None):
    query = select(LendingMpesaRequest.id).where(
        LendingMpesaRequest.merchant_id == merchant_id,
        LendingMpesaRequest.loan_reference == loan_reference,
        LendingMpesaRequest.status == "prepared")
    if exclude_request_id is not None:
        query = query.where(LendingMpesaRequest.id != exclude_request_id)
    return db.scalar(query.limit(1)) is not None


def _hold_exists(db, merchant_id, loan_reference):
    return db.scalar(select(LoanRepaymentHold.id).join(
        Application, Application.id == LoanRepaymentHold.application_id).where(
        Application.merchant_id == merchant_id, Application.environment == "test",
        LoanRepaymentHold.loan_reference == loan_reference).limit(1)) is not None


def _route(db, merchant_id, application_id, capability, amount_minor, direction):
    """Require exact company application profile; no master/merchant fallback."""
    app = db.get(Application, application_id)
    blockers = []
    profile = None
    readiness = None
    if not app or app.merchant_id != merchant_id or app.environment != "test" or app.status != "active":
        raise ValueError("Unavailable test application")
    try:
        profile = _company_profile(db, app, "sandbox")
    except TransactionError:
        blockers.append("company_profile_ambiguous")
    if profile is None or profile.application_id != app.id:
        blockers.append("exact_application_profile_required")
    else:
        shortcode = _profile_checks(profile, "sandbox", "company", blockers)
        metadata = profile.metadata_json
        caps = metadata.get("capabilities") if isinstance(metadata, dict) else None
        if not isinstance(caps, dict) or caps.get(capability) is not True:
            blockers.append("company_product_not_approved")
        try:
            readiness = check_account_readiness(db, merchant_id=merchant_id, environment="sandbox")
            if shortcode != readiness.funding_shortcode or shortcode == readiness.gateway_shortcode:
                blockers.append("company_shortcode_ownership_mismatch")
        except TransactionError:
            blockers.append("verified_account_or_commercial_approval_required")
    try:
        quote = commission_quote(db, merchant_id, direction, amount_minor)
    except TransactionError:
        quote = None
        blockers.append("commission_quote_unavailable")
    if readiness is not None and quote is not None and readiness.agreement_version != quote["agreement_version"]:
        blockers.append("commercial_agreement_mismatch")
    # Digest the exact profile revision and verified account association, never
    # expose credentials or account numbers. Terms changes invalidate a saved
    # preflight; this is not a certification or provider signature.
    fingerprint = None
    if profile is not None and readiness is not None and quote is not None and not blockers:
        canonical = {"merchant_id": merchant_id, "application_id": application_id,
                     "profile_id": profile.id, "profile_revision": utc(profile.updated_at).isoformat(),
                     "funding_shortcode": readiness.funding_shortcode,
                     "gateway_shortcode": readiness.gateway_shortcode,
                     "agreement_version": quote["agreement_version"],
                     "commission_minor": quote["commission_minor"], "provider_cost_payer": quote["provider_cost_payer"],
                     "capability": capability}
        fingerprint = hashlib.sha256(json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return blockers, quote, fingerprint


def _base(data, merchant_id, application_id, binding, blockers, quote, fingerprint):
    return {
        "schema_version": 1, "source": "offline_lending_preflight", "provider": "mpesa",
        "environment": "test", "currency": "LSL", "merchant_id": merchant_id,
        "application_id": application_id, "external_company_id": binding.external_company_id,
        "platform": binding.platform, "loan_reference": str(data.loan_reference),
        "customer_id": str(data.customer_id), "reference": data.reference.upper(),
        "purpose": data.purpose, "requested_minor": data.amount_minor,
        "estimated_commission_minor": quote["commission_minor"] if quote else None,
        "agreement_version": quote["agreement_version"] if quote else None,
        "provider_cost_payer": quote["provider_cost_payer"] if quote else None,
        "provider_cost_minor": None, "routing_fingerprint": fingerprint,
        "configuration_and_reference_checks_passed": not blockers,
        "blockers": list(dict.fromkeys(blockers)),
        "outcome": "offline_plan_prepared" if not blockers else "review_required",
        "retry_authorized": False, "persisted": False, **FALSE_FLAGS,
    }


def disbursement_preflight(db, *, merchant_id, application_id, binding, data, today: date, exclude_request_id=None):
    _customer(db, application_id, data.customer_id)
    loan = str(data.loan_reference)
    snapshot = latest_snapshot(db, merchant_id=merchant_id, application_id=application_id,
                               loan_reference=loan, today=today)
    if snapshot and snapshot["customer_id"] != str(data.customer_id):
        raise ValueError("Loan customer mismatch")
    blockers, quote, fingerprint = _route(db, merchant_id, application_id, "payout", data.amount_minor, "outgoing")
    if _existing_reference(db, merchant_id, data.reference.upper(), exclude_request_id):
        blockers.append("existing_reference_requires_reconciliation")
    if _open_request_exists(db, merchant_id, loan, exclude_request_id):
        blockers.append("open_lending_request_requires_review")
    if _hold_exists(db, merchant_id, loan):
        blockers.append("existing_loan_hold_requires_reconciliation")
    # Reuse the existing company-funded B2C readiness checks without exposing
    # its master identity, account coordinates, profile revisions or actor IDs.
    try:
        plan = preview_disbursement(db, company_id=merchant_id, application_id=application_id,
            amount_minor=data.amount_minor, source_reference=data.reference,
            beneficiary_reference=str(data.customer_id), exclude_lending_request_id=exclude_request_id)
        if not plan["configuration_checks_passed"]:
            blockers.append("direct_disbursement_configuration_incomplete")
    except TransactionError:
        blockers.append("direct_disbursement_configuration_incomplete")
    result = _base(data, merchant_id, application_id, binding, blockers, quote, fingerprint)
    result.update(planned_borrower_minor=data.amount_minor if not blockers else 0,
                  funding_source="company_own_shortcode", borrower_verified=False,
                  loan_approval_verified=False, funding_available_verified=False)
    return result


def checkout_preflight(db, *, merchant_id, application_id, binding, data, today: date, exclude_request_id=None):
    _customer(db, application_id, data.customer_id)
    loan = str(data.loan_reference)
    snapshot = latest_snapshot(db, merchant_id=merchant_id, application_id=application_id,
                               loan_reference=loan, today=today)
    if (not snapshot or snapshot["customer_id"] != str(data.customer_id)
            or snapshot["version"] != data.expected_snapshot_version
            or snapshot["fingerprint"] != data.expected_snapshot_fingerprint
            or not snapshot["current_business_date"]):
        raise ValueError("Current owned lender snapshot required")
    blockers, quote, fingerprint = _route(db, merchant_id, application_id, "collection", data.amount_minor, "incoming")
    outstanding, remaining = snapshot["outstanding_minor"], snapshot["installment_remaining_minor"]
    if data.amount_minor > outstanding:
        blockers.append("amount_exceeds_outstanding")
    if data.purpose == "installment" and data.amount_minor != remaining:
        blockers.append("exact_installment_amount_required")
    if data.purpose == "partial_repayment" and not data.amount_minor < remaining:
        blockers.append("partial_amount_must_be_below_installment")
    if _existing_reference(db, merchant_id, data.reference.upper(), exclude_request_id):
        blockers.append("existing_reference_requires_reconciliation")
    if _open_request_exists(db, merchant_id, loan, exclude_request_id):
        blockers.append("open_lending_request_requires_review")
    if _hold_exists(db, merchant_id, loan):
        blockers.append("existing_loan_hold_requires_reconciliation")
    result = _base(data, merchant_id, application_id, binding, blockers, quote, fingerprint)
    result.update(snapshot_version=snapshot["version"], snapshot_fingerprint=snapshot["fingerprint"],
                  snapshot_as_of=snapshot["as_of"], planned_collection_minor=data.amount_minor if not blockers else 0,
                  outstanding_minor=outstanding, installment_remaining_minor=remaining,
                  settlement_quote_reference=str(data.settlement_quote_reference) if data.settlement_quote_reference else None,
                  settlement_quote_verified=False, debt_verified=False, checkout_issued=False,
                  borrower_consent_verified=False, destination="company_own_shortcode")
    return result


def plan_payload(row, binding):
    """A local administrator-created plan is not a payout or payment receipt."""
    return {
        "id": row.id, "merchant_id": row.company_id, "application_id": row.application_id,
        "external_company_id": binding.external_company_id, "platform": binding.platform,
        "environment": "test", "currency": row.currency, "reference": row.source_reference,
        "beneficiary_reference": row.beneficiary_reference, "amount_minor": row.amount_minor,
        "status": row.status, "created_at": row.created_at.isoformat(),
        "source": "local_disbursement_plan", "persisted": True,
        "retry_authorized": False, **FALSE_FLAGS,
    }
