"""Read-only M-PESA authorization readiness; local records are not provider evidence."""
from sqlalchemy import select

from database.models import ProviderConfiguration, TenantProviderAccount
from integrations.mpesa.contracts import MPESA_CAPABILITY_KEYS
from services.mpesa_direct_b2b_preview import _profile_checks
from services.mpesa_certification import certification_summary
from services.mpesa_pass_through_lifecycle import TransactionError
from services.mpesa_pass_through_readiness import check_account_readiness


def assess_company_readiness(db, *, app, environment):
    """Caller must resolve and authorize the exact company and application first.

    No credentials are decrypted, provider requests sent, or state changed.
    Never treat an operator's configured capability as provider authorization.
    """
    scope = select(ProviderConfiguration).where(
        ProviderConfiguration.merchant_id == app.merchant_id,
        ProviderConfiguration.provider == "mpesa",
    )
    exact = db.scalars(scope.where(ProviderConfiguration.application_id == app.id)).all()
    inherited = db.scalars(scope.where(ProviderConfiguration.application_id.is_(None),
        ProviderConfiguration.environment == environment,
        ProviderConfiguration.enabled.is_(True))).all()
    # Never use merchant-wide credentials as evidence of independent application setup.
    row = exact[0] if len(exact) == 1 and exact[0].environment == environment else None
    profile_status = ("ambiguous" if len(exact) > 1 else
                      "environment_mismatch" if exact and row is None else
                      "application_profile" if row is not None else
                      "inherited_only" if inherited else "not_configured")
    metadata = row.metadata_json if row is not None and isinstance(row.metadata_json, dict) else {}
    requested = metadata.get("requested_capabilities")
    configured = metadata.get("capabilities")
    capabilities = [{
        "product": key,
        "requested": isinstance(requested, list) and key in requested,
        "locally_configured": isinstance(configured, dict) and configured.get(key) is True,
        "provider_authorized": False,
    } for key in MPESA_CAPABILITY_KEYS]
    blockers = []
    shortcode = _profile_checks(row, environment, "company", blockers)
    credentials = {
        "api_key_present": bool(row is not None and row.api_key_ciphertext),
        "public_key_present": bool(row is not None and row.public_key),
        "origin_present": bool(row is not None and row.origin),
    }
    accounts = db.scalars(select(TenantProviderAccount).where(
        TenantProviderAccount.merchant_id == app.merchant_id,
        TenantProviderAccount.provider == "mpesa",
        TenantProviderAccount.environment == environment,
        TenantProviderAccount.ownership_status == "verified",
        TenantProviderAccount.enabled.is_(True),
    )).all()
    account_matches = bool(shortcode and len(accounts) == 1 and accounts[0].shortcode == shortcode)
    try:
        account_readiness = check_account_readiness(db, merchant_id=app.merchant_id, environment=environment)
        account_ready = bool(shortcode and account_readiness.funding_shortcode == shortcode)
    except TransactionError:
        account_ready = False
    checks = {
        "application_profile": row is not None and not inherited,
        "credential_fields_present": all(credentials.values()),
        "shortcode_ownership_matches": account_matches,
        "company_and_master_accounts_ready": account_ready,
        "profile_configuration_checks_passed": not blockers and row is not None,
        "direct_debit_locally_configured": any(c["product"] == "direct_debit" and c["locally_configured"] for c in capabilities),
    }
    return {
        "source": "offline_mpesa_authorization_readiness",
        "merchant_id": app.merchant_id, "application_id": app.id,
        "environment": environment, "profile_status": profile_status,
        "inherited_profile_present": bool(inherited),
        "credentials": credentials, "checks": checks, "capabilities": capabilities,
        "certification_summary": certification_summary(db, app=app, environment=environment),
        "local_rehearsal_ready": environment == "sandbox" and all(checks.values()),
        "credential_connectivity_verified": False, "provider_authorized": False,
        "customer_consent_verified": False, "execution_authorized": False,
        "dispatch_enabled": False,
        "activation_requirements": [
            "provider_confirmed_application_credentials",
            "provider_confirmed_products_and_direct_debit_terms",
            "provider_test_and_certification_evidence",
            "customer_consent_and_mandate_verification",
            "approved_operational_controls_and_separate_release",
        ],
    }
