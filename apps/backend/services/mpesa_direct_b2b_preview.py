"""Read-only direct B2B planning between an independent company and Ithute.

No provider construction, credential decryption, ledger posting, transfer
record, or money movement. This is intentionally not a dispatch API.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models import (
    Application, GatewayProviderConfiguration, Merchant, PlatformMerchantSettings,
    ProviderConfiguration, TenantMerchantContract,
)
from services.mpesa_pass_through_lifecycle import TransactionError
from services.mpesa_pass_through_readiness import check_account_readiness


Direction = Literal["company_to_master", "master_to_company"]
Purpose = Literal["commission_payment", "funding_transfer"]


def _company_profile(db: Session, app: Application, environment: str):
    scope = select(ProviderConfiguration).where(
        ProviderConfiguration.merchant_id == app.merchant_id,
        ProviderConfiguration.provider == "mpesa",
    )
    exact = db.scalars(scope.where(ProviderConfiguration.application_id == app.id)).all()
    rows = exact or db.scalars(scope.where(
        ProviderConfiguration.application_id.is_(None),
        ProviderConfiguration.environment == environment,
    )).all()
    if len(rows) > 1:
        raise TransactionError("Ambiguous company M-PESA configuration")
    return rows[0] if rows else None


def _profile_checks(profile, environment: str, role: str, blockers: list[str]) -> str | None:
    if profile is None:
        blockers.append(f"{role}_profile_missing")
        return None
    if profile.environment != environment:
        blockers.append(f"{role}_environment_mismatch")
        # Never disclose a shortcode from an environment outside the preview.
        return None
    code = str(profile.service_provider_code or "").strip()
    if not re.fullmatch(r"[0-9]{4,12}", code) or (environment == "production" and set(code) == {"0"}):
        blockers.append(f"{role}_shortcode_invalid")
        code = ""
    if not profile.enabled or profile.mode != "live" or getattr(profile, "active", True) is not True:
        blockers.append(f"{role}_profile_not_active")
    if not all((profile.api_key_ciphertext, profile.public_key, profile.origin)):
        blockers.append(f"{role}_credentials_incomplete")
    if environment == "production" and profile.origin == "*":
        blockers.append(f"{role}_origin_invalid")
    if (profile.market, profile.country, profile.currency) != ("vodacomLES", "LES", "LSL"):
        blockers.append(f"{role}_market_mismatch")
    return code or None


def preview_direct_b2b(db: Session, *, company_id: str, application_id: str,
                       direction: Direction, purpose: Purpose, amount_minor: int,
                       now: datetime | None = None) -> dict:
    """Resolve two independent identities from trusted records, never input shortcodes.

    The amount is a proposed principal, NOT an approved commission invoice,
    wallet balance or verified fee payable. A transfer fee is deliberately not
    calculated here; provider costs and authorized payable evidence belong to
    separate certified execution stages.
    """
    if direction not in ("company_to_master", "master_to_company"):
        raise TransactionError("Invalid B2B direction")
    if purpose not in ("commission_payment", "funding_transfer"):
        raise TransactionError("Invalid B2B purpose")
    if purpose == "commission_payment" and direction != "company_to_master":
        raise TransactionError("Commission payment must be company to master")
    if type(amount_minor) is not int or not 1 <= amount_minor <= 100_000_000_000:
        raise TransactionError("Positive LSL amount in minor units required")
    at = now or datetime.now(timezone.utc)
    active = db.scalars(select(PlatformMerchantSettings).where(
        PlatformMerchantSettings.active.is_(True),
    )).all()
    if len(active) != 1 or active[0].merchant_id == company_id or active[0].shared_custody_enabled:
        raise TransactionError("Independent company and active non-custodial master required")
    master_id = active[0].merchant_id
    company, master = db.get(Merchant, company_id), db.get(Merchant, master_id)
    app = db.get(Application, application_id)
    if not company or not master or company.status != "active" or master.status != "active":
        raise TransactionError("Active company and master merchants required")
    if not app or app.merchant_id != company_id or app.status != "active":
        raise TransactionError("Application outside company scope")
    if app.environment not in ("test", "live"):
        raise TransactionError("Unsupported application environment")
    environment = "sandbox" if app.environment == "test" else "production"
    contract = db.scalar(select(TenantMerchantContract).where(
        TenantMerchantContract.master_merchant_id == master_id,
        TenantMerchantContract.tenant_merchant_id == company_id,
    ))
    if not contract or contract.custody_mode != "own_shortcode" or contract.status not in ("pending", "approved"):
        raise TransactionError("Own-shortcode company enrollment required")

    blockers: list[str] = []
    company_profile = _company_profile(db, app, environment)
    master_profiles = db.scalars(select(GatewayProviderConfiguration).where(
        GatewayProviderConfiguration.provider == "mpesa",
        GatewayProviderConfiguration.environment == environment,
    )).all()
    if len(master_profiles) > 1:
        raise TransactionError("Ambiguous master M-PESA configuration")
    master_profile = master_profiles[0] if master_profiles else None
    company_shortcode = _profile_checks(company_profile, environment, "company", blockers)
    master_shortcode = _profile_checks(master_profile, environment, "master", blockers)
    if company_shortcode and company_shortcode == master_shortcode:
        blockers.append("same_shortcode")
    # Existing verified-account checks include KYC, active contract, expiry,
    # one approved commercial agreement, and independent verified ownership.
    agreement_version = None
    try:
        readiness = check_account_readiness(db, merchant_id=company_id, environment=environment, now=at)
        agreement_version = readiness.agreement_version
        if readiness.funding_shortcode != company_shortcode:
            blockers.append("company_shortcode_ownership_mismatch")
        if readiness.gateway_shortcode != master_shortcode:
            blockers.append("master_shortcode_ownership_mismatch")
    except TransactionError:
        blockers.append("verified_account_or_commercial_approval_required")

    company_party = {"merchant_id": company.id, "merchant_name": company.name,
                     "role": "company", "shortcode": company_shortcode}
    master_party = {"merchant_id": master.id, "merchant_name": master.name,
                    "role": "master", "shortcode": master_shortcode}
    from_company = direction == "company_to_master"
    sender_profile = company_profile if from_company else master_profile
    capabilities = (sender_profile.metadata_json or {}).get("capabilities") if sender_profile else None
    if not isinstance(capabilities, dict) or capabilities.get("transfer") is not True:
        blockers.append("sender_b2b_product_not_approved")
    sender_scope = "master_gateway" if not from_company else (
        "company_application" if company_profile and company_profile.application_id else "company_merchant"
    )
    # No public key, secret, session key, raw provider response or internal
    # credential material is returned by this planner.
    return {
        "environment": environment, "company_id": company_id, "application_id": application_id,
        "direction": direction, "purpose": purpose, "currency": "LSL",
        "proposed_amount_minor": amount_minor, "planned_recipient_amount_minor": amount_minor,
        "sender": company_party if from_company else master_party,
        "recipient": master_party if from_company else company_party,
        "sender_credential_scope": sender_scope,
        "agreement_version": agreement_version,
        "profile_bindings": {
            "company": {"profile_id": company_profile.id, "updated_at": company_profile.updated_at.isoformat()} if company_profile else None,
            "master": {"profile_id": master_profile.id, "updated_at": master_profile.updated_at.isoformat()} if master_profile else None,
        },
        "configuration_checks_passed": not blockers,
        "configuration_blockers": blockers,
        "fee_payable_verified": False, "provider_cost_verified": False,
        "live_execution_authorized": False, "money_moved": False,
        "dispatch_blocker": "Separate provider certification, payable or funding authorization and approved execution required",
    }
