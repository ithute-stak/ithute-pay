"""Company-funded direct B2C plans. No payout, provider or ledger write."""
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from database.models import (
    Application, LendingMpesaRequest, Merchant, MpesaDirectDisbursementPlan, Payout, PlatformMerchantSettings,
    TenantMerchantContract,
)
from services.audit import write_audit
from services.mpesa_direct_b2b_preview import _company_profile, _profile_checks
from services.mpesa_direct_b2b_requests import KEY, _ref, _scope
from services.mpesa_direct_commission import commission_quote
from services.mpesa_pass_through_lifecycle import TransactionError
from services.mpesa_pass_through_readiness import check_account_readiness


def _existing_payout(db, company_id, app_environment, source_reference):
    # An existing legacy payout with the same business reference must be
    # investigated; never create a new plan as a substitute for a retry.
    return db.scalar(select(Payout.id).join(
        Application, Application.id == Payout.application_id,
    ).where(Payout.merchant_id == company_id, Application.merchant_id == company_id,
            Application.environment == app_environment,
            func.upper(func.trim(Payout.reference)) == source_reference).limit(1))


def preview(db: Session, *, company_id: str, application_id: str,
            amount_minor: int, source_reference: str, beneficiary_reference: str, exclude_lending_request_id: str | None = None) -> dict:
    environment = _scope(db, company_id, application_id)
    source_reference, beneficiary_reference = _ref(source_reference), _ref(beneficiary_reference)
    if type(amount_minor) is not int or not 1 <= amount_minor <= 100_000_000_000:
        raise TransactionError("Positive LSL amount in minor units required")
    company, app = db.get(Merchant, company_id), db.get(Application, application_id)
    master = db.scalar(select(PlatformMerchantSettings).where(PlatformMerchantSettings.active.is_(True)))
    if (company.status != "active" or app.status != "active" or not master
            or master.merchant_id == company_id or master.shared_custody_enabled):
        raise TransactionError("Active independent company and application required")
    contract = db.scalar(select(TenantMerchantContract).where(
        TenantMerchantContract.master_merchant_id == master.merchant_id,
        TenantMerchantContract.tenant_merchant_id == company_id,
        TenantMerchantContract.custody_mode == "own_shortcode",
        TenantMerchantContract.status.in_(("pending", "approved")),
    ))
    if not contract:
        raise TransactionError("Own-shortcode company enrollment required")
    blockers = []
    profile = _company_profile(db, app, environment)
    shortcode = _profile_checks(profile, environment, "company", blockers)
    capabilities = (profile.metadata_json or {}).get("capabilities") if profile else None
    if not isinstance(capabilities, dict) or capabilities.get("payout") is not True:
        blockers.append("company_b2c_product_not_approved")
    agreement_version = None
    try:
        readiness = check_account_readiness(db, merchant_id=company_id, environment=environment)
        agreement_version = readiness.agreement_version
        if readiness.funding_shortcode != shortcode or readiness.gateway_shortcode == shortcode:
            blockers.append("company_shortcode_ownership_mismatch")
    except TransactionError:
        blockers.append("verified_account_or_commercial_approval_required")
    quote = None
    try:
        quote = commission_quote(db, company_id, "outgoing", amount_minor)
        if agreement_version is not None and quote["agreement_version"] != agreement_version:
            blockers.append("commercial_agreement_mismatch")
    except TransactionError:
        blockers.append("commission_quote_unavailable")
    if _existing_payout(db, company_id, app.environment, source_reference):
        blockers.append("existing_payout_reference")
    if environment == "sandbox":
        requests = select(LendingMpesaRequest.id).where(
            LendingMpesaRequest.merchant_id == company_id,
            LendingMpesaRequest.reference == source_reference)
        if exclude_lending_request_id is not None:
            requests = requests.where(LendingMpesaRequest.id != exclude_lending_request_id)
        if db.scalar(requests.limit(1)) is not None:
            blockers.append("existing_lending_request_reference")
    fee = quote["commission_minor"] if quote else None
    # This is merely an illustrative accounting treatment. Principal goes
    # directly from company wallet to borrower, not through Ithute clearing.
    journal = None if fee is None else ([] if fee == 0 else [
        {"account_code": "1020", "debit_minor": fee, "credit_minor": 0},
        {"account_code": "4000", "debit_minor": 0, "credit_minor": fee},
    ])
    return {
        "company_id": company_id, "application_id": application_id, "master_id": master.merchant_id,
        "environment": environment, "currency": "LSL", "source_reference": source_reference,
        "beneficiary_reference": beneficiary_reference, "sender_shortcode": shortcode,
        "sender_credential_scope": "company_application" if profile and profile.application_id else "company_merchant",
        "profile_binding": {"profile_id": profile.id, "updated_at": profile.updated_at.isoformat()} if profile else None,
        "principal_minor": amount_minor, "planned_borrower_amount_minor": amount_minor,
        "estimated_commission_minor": fee, "agreement_version": quote["agreement_version"] if quote else None,
        "provider_cost_payer": quote["provider_cost_payer"] if quote else None,
        "provider_cost_minor": None, "minimum_company_principal_minor": amount_minor,
        "illustrative_commission_journal": journal, "journal_posted": False,
        "configuration_checks_passed": not blockers, "configuration_blockers": blockers,
        "funding_available_verified": False, "beneficiary_verified": False,
        "live_execution_authorized": False, "money_moved": False,
    }


def serialize(row):
    return {
        "id": row.id, "company_id": row.company_id, "application_id": row.application_id,
        "environment": row.environment, "currency": row.currency, "amount_minor": row.amount_minor,
        "source_reference": row.source_reference, "beneficiary_reference": row.beneficiary_reference,
        "sender_shortcode": row.sender_shortcode, "status": row.status,
        "requested_by": row.requested_by, "reviewed_by": row.reviewed_by,
        "review_reference": row.review_reference, "created_at": row.created_at.isoformat(),
        "reviewed_at": row.reviewed_at.isoformat() if row.reviewed_at else None,
        "request_snapshot": row.request_snapshot, "review_snapshot": row.review_snapshot,
        "funding_available_verified": False, "beneficiary_verified": False,
        "journal_posted": False, "live_execution_authorized": False, "money_moved": False,
    }


def create(db: Session, *, company_id: str, application_id: str, actor_id: str, amount_minor: int,
           source_reference: str, beneficiary_reference: str, idempotency_key: str):
    environment = _scope(db, company_id, application_id, lock=True)
    source_reference, beneficiary_reference = _ref(source_reference), _ref(beneficiary_reference)
    if not isinstance(idempotency_key, str) or not KEY.fullmatch(idempotency_key):
        raise TransactionError("Valid idempotency key required")
    if type(amount_minor) is not int or not 1 <= amount_minor <= 100_000_000_000:
        raise TransactionError("Positive LSL amount in minor units required")
    existing = db.scalar(select(MpesaDirectDisbursementPlan).where(
        MpesaDirectDisbursementPlan.company_id == company_id,
        MpesaDirectDisbursementPlan.application_id == application_id,
        MpesaDirectDisbursementPlan.idempotency_key == idempotency_key,
    ))
    if existing:
        if (existing.amount_minor, existing.source_reference, existing.beneficiary_reference) != (
            amount_minor, source_reference, beneficiary_reference,
        ):
            raise TransactionError("Idempotency key already used for a different plan")
        return existing
    if db.scalar(select(MpesaDirectDisbursementPlan.id).where(
        MpesaDirectDisbursementPlan.company_id == company_id,
        MpesaDirectDisbursementPlan.environment == environment,
        MpesaDirectDisbursementPlan.source_reference == source_reference,
    )):
        raise TransactionError("Disbursement reference already recorded in this environment")
    snapshot = preview(db, company_id=company_id, application_id=application_id, amount_minor=amount_minor,
                       source_reference=source_reference, beneficiary_reference=beneficiary_reference)
    if "existing_payout_reference" in snapshot["configuration_blockers"]:
        raise TransactionError("Existing payout reference requires reconciliation")
    if not snapshot["configuration_checks_passed"]:
        raise TransactionError("Outstanding configuration checks prevent registering a plan")
    row = MpesaDirectDisbursementPlan(
        company_id=company_id, application_id=application_id, master_id=snapshot["master_id"],
        environment=environment, currency="LSL", amount_minor=amount_minor,
        source_reference=source_reference, beneficiary_reference=beneficiary_reference,
        idempotency_key=idempotency_key, sender_shortcode=snapshot["sender_shortcode"],
        requested_by=actor_id, status="pending_review", request_snapshot=snapshot,
    )
    db.add(row); db.flush()
    write_audit(db, actor_type="user", actor_id=actor_id, action="mpesa_direct_disbursement.requested",
                resource_type="mpesa_direct_disbursement_plan", resource_id=row.id, merchant_id=company_id,
                metadata={"application_id": application_id, "environment": environment})
    return row


def list_plans(db, *, company_id, application_id):
    _scope(db, company_id, application_id)
    return db.scalars(select(MpesaDirectDisbursementPlan).where(
        MpesaDirectDisbursementPlan.company_id == company_id,
        MpesaDirectDisbursementPlan.application_id == application_id,
    ).order_by(MpesaDirectDisbursementPlan.created_at.desc(), MpesaDirectDisbursementPlan.id).limit(100)).all()


def review(db, *, company_id, application_id, plan_id, actor_id, approve, evidence_reference):
    _scope(db, company_id, application_id, lock=True)
    evidence_reference = _ref(evidence_reference)
    row = db.scalar(select(MpesaDirectDisbursementPlan).where(
        MpesaDirectDisbursementPlan.company_id == company_id,
        MpesaDirectDisbursementPlan.application_id == application_id,
        MpesaDirectDisbursementPlan.id == plan_id,
    ).with_for_update())
    if row is None:
        return None
    if row.requested_by == actor_id:
        raise TransactionError("Independent reviewer required")
    desired = "approved_plan" if approve else "rejected"
    if row.status != "pending_review":
        if (row.status, row.reviewed_by, row.review_reference) == (desired, actor_id, evidence_reference):
            return row
        raise TransactionError("Plan already reviewed")
    if approve:
        current = preview(db, company_id=company_id, application_id=application_id,
                          amount_minor=row.amount_minor, source_reference=row.source_reference,
                          beneficiary_reference=row.beneficiary_reference)
        if not current["configuration_checks_passed"]:
            raise TransactionError("Outstanding configuration checks prevent plan approval")
        # Do not approve a loan against a changed company, funding identity,
        # credentials, environment or commercial fee from the original plan.
        immutable = ("master_id", "environment", "sender_shortcode", "profile_binding",
                     "estimated_commission_minor", "agreement_version", "provider_cost_payer")
        if any(current[k] != row.request_snapshot[k] for k in immutable):
            raise TransactionError("Disbursement routing or commercial terms changed; investigate original plan")
        row.review_snapshot = current
    else:
        row.review_snapshot = {"decision": "rejected"}
    row.status, row.reviewed_by, row.review_reference = desired, actor_id, evidence_reference
    row.reviewed_at = datetime.now(timezone.utc)
    db.flush()
    write_audit(db, actor_type="user", actor_id=actor_id, action="mpesa_direct_disbursement.reviewed",
                resource_type="mpesa_direct_disbursement_plan", resource_id=row.id, merchant_id=company_id,
                metadata={"application_id": application_id, "environment": row.environment, "status": desired})
    return row
