"""Read-only company PayFac certification inventory, never certification itself."""
from datetime import datetime, timezone

from sqlalchemy import func, select

from database.models import (
    ApiKey, Event, PlatformMerchantSettings, TenantMerchantContract,
    IVeriPayfacProfile, IVeriPayfacRecurringMapping, IVeriPayfacInstallmentRoute,
    IVeriPayfacCommissionDestination, IVeriPayfacLoanBinding, IVeriPayfacSplitEvidence,
    IVeriPayfacDisbursement, IVeriPayfacBeneficiary,
)
from database.models.card_installment import CardInstallmentFeeSnapshot
from database.models.iveri import IVeriAgreement
from services import payfac_routing as routing
from services.payfac_commission import reviewed_reference

SCOPES = ("payments:collections:test", "payments:disbursements:test",
          "payments:disbursements:submit:test")
EXTERNAL_BLOCKERS = (
    "bank_approved_payfac_submerchant_onboarding",
    "verified_company_settlement_and_funding_accounts",
    "bank_approved_master_token_and_mandate_chain",
    "authenticated_collection_outcomes_and_settlement_reports",
    "bank_approved_commission_settlement_arrangement",
    "bank_approved_disbursement_rail_and_beneficiary_verification",
    "bank_certification_and_controlled_uat",
    "production_activation_approval",
)


def _utc(stamp):
    return stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp.astimezone(timezone.utc)


def _reviewed(row):
    return bool(row.reviewed_by and row.proposed_by != row.reviewed_by)


def _count(db, model, *filters):
    return db.scalar(select(func.count()).select_from(model).where(*filters))


def inventory(db, *, merchant_id, application_id):
    """Separate current local configuration from historical evidence and external gates.

    Never return credentials, identifiers for bank/borrower/loan, or monetary
    details. Counts indicate records exist, not that historical records are
    current or that any financial operation is safe.
    """
    app = routing._application(db, merchant_id, application_id)
    master = db.scalar(select(PlatformMerchantSettings).where(PlatformMerchantSettings.active.is_(True)))
    if master is not None and master.merchant_id == merchant_id:
        raise routing.PayfacRouteError(404, "Active test company application unavailable")
    now = datetime.now(timezone.utc)
    contract = db.scalar(select(TenantMerchantContract).where(TenantMerchantContract.tenant_merchant_id == merchant_id))
    contract_state = "not_recorded"
    if contract is not None:
        contract_state = "local_reviewed" if (
            master is not None and contract.master_merchant_id == master.merchant_id
            and contract.status == "approved" and contract.kyc_status == "verified"
            and contract.custody_mode == "own_shortcode"
            and (contract.effective_at is None or _utc(contract.effective_at) <= now)
            and (contract.expires_at is None or _utc(contract.expires_at) > now)
        ) else "blocked"
    profile = db.get(IVeriPayfacProfile, app.id)
    mapping = db.get(IVeriPayfacRecurringMapping, app.id)
    profile_state = "not_recorded" if profile is None else "blocked"
    initial_state = "not_recorded" if profile is None else "blocked"
    recurring_state = "not_recorded" if mapping is None else "blocked"
    destination_state = "not_recorded"
    if profile is not None:
        destination = db.get(IVeriPayfacCommissionDestination, profile.master_application_id)
        if destination is not None:
            destination_state = "blocked"
        if profile.state == "pending":
            profile_state = "pending_review"
        elif profile.state == "suspended":
            profile_state = "suspended"
        elif profile.state == "reviewed" and _reviewed(profile):
            profile_state = "local_reviewed"
        try:
            current, config = routing._master(db, profile.master_application_id, app)
            if current.version == profile.master_profile_version:
                # Reuse the existing descriptor validator; staged config alone
                # is not a reviewed route.
                routing._fixture(profile, merchant_id, config)
                initial_state = "local_current"
                if destination is not None and reviewed_reference(db,
                    application_id=profile.master_application_id,
                    profile_version=current.version) is not None:
                    destination_state = "local_reviewed"
            else:
                initial_state = "stale_or_unbound"
        except ValueError:
            initial_state = "blocked"
        if mapping is not None:
            if not _reviewed(mapping):
                recurring_state = "pending_review"
            else:
                try:
                    routing.resolve_recurring_route(db, merchant_id=merchant_id, application_id=app.id)
                    recurring_state = "local_current"
                except ValueError:
                    recurring_state = "blocked"
    agreements = db.scalars(select(IVeriAgreement).where(IVeriAgreement.merchant_id == merchant_id,
        IVeriAgreement.status == "approved").limit(2)).all()
    agreement_state = "not_recorded"
    if agreements:
        agreement_state = "local_reviewed" if (len(agreements) == 1
            and agreements[0].approved_by and agreements[0].approved_by != agreements[0].proposed_by
            and agreements[0].approved_at is not None and _utc(agreements[0].approved_at) <= now) else "blocked"

    # Only metadata needed for counts is selected; never load key hashes.
    keys = db.execute(select(ApiKey.prefix, ApiKey.scopes, ApiKey.expires_at).where(
        ApiKey.application_id == app.id, ApiKey.revoked_at.is_(None))).all()
    credentials = {scope: 0 for scope in SCOPES}
    for prefix, scopes, expiry in keys:
        if (prefix.startswith("ipb_test_") and isinstance(scopes, list) and len(scopes) == 1
                and isinstance(scopes[0], str) and scopes[0] in credentials
                and (expiry is None or _utc(expiry) > now)):
            credentials[scopes[0]] += 1

    route = IVeriPayfacInstallmentRoute
    scoped_route = route.application_id == app.id
    loan = IVeriPayfacDisbursement
    beneficiary = IVeriPayfacBeneficiary
    # Historical counts intentionally include suspended or superseded rows.
    # No current-match claim is derived from a nonzero count.
    history = {
        "installment_routes": _count(db, route, scoped_route),
        "loan_bindings": db.scalar(select(func.count()).select_from(IVeriPayfacLoanBinding)
            .join(route, route.installment_id == IVeriPayfacLoanBinding.route_installment_id).where(scoped_route)),
        "fee_quotes": db.scalar(select(func.count()).select_from(CardInstallmentFeeSnapshot)
            .join(route, route.installment_id == CardInstallmentFeeSnapshot.installment_id).where(scoped_route)),
        "synthetic_split_reports": db.scalar(select(func.count()).select_from(IVeriPayfacSplitEvidence)
            .join(route, route.installment_id == IVeriPayfacSplitEvidence.installment_id).where(scoped_route)),
        "disbursement_proposals": _count(db, loan, loan.application_id == app.id, loan.merchant_id == merchant_id),
        "reviewed_disbursements": _count(db, loan, loan.application_id == app.id,
            loan.merchant_id == merchant_id, loan.state == "reviewed"),
        "beneficiaries": _count(db, beneficiary, beneficiary.application_id == app.id),
        "reviewed_beneficiaries": _count(db, beneficiary, beneficiary.application_id == app.id,
            beneficiary.state == "reviewed"),
        "offline_events": _count(db, Event, Event.application_id == app.id,
            Event.merchant_id == merchant_id, Event.event_type.like("payfac.rehearsal.%")),
    }
    return {
        "schema_version": 1, "source": "internal_payfac_evidence_inventory",
        "merchant_id": merchant_id, "application_id": app.id, "environment": "test",
        "settlement_model": "provider_direct", "release_decision": "no_go",
        "checks": {"tenant_contract": contract_state, "company_profile": profile_state,
            "initial_master_profile": initial_state, "recurring_mapping": recurring_state,
            "commission_destination": destination_state, "commercial_agreement": agreement_state},
        "unexpired_test_credentials": credentials, "historical_evidence": history,
        "external_blockers": list(EXTERNAL_BLOCKERS),
        "bank_accounts_verified": False, "provider_certified": False,
        "payment_verified": False, "settlement_verified": False, "split_approved": False,
        "bank_disbursement_approved": False, "execution_authorized": False,
        "dispatch_enabled": False, "posting_enabled": False, "live_enabled": False,
    }
