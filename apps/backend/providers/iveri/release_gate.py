"""Read-only release assessment. No result of this module grants execution."""
from sqlalchemy import select, func, or_
from database.models import ProviderConfiguration, GatewayProviderConfiguration
from integrations.registry import PROVIDER_BUILDERS
from .readiness import sandbox_readiness

ADDITIONAL_BLOCKERS=(
    "approved_test_instruments",
    "provider_settlement_report_validation",
    "certified_financial_posting",
    "independent_security_assessment",
    "production_release_approval",
    # Additional controls identified in the supplied Nedbank merchant pack.
    # Applicable local terms must be confirmed by the acquiring bank.
    "acquirer_3ds_and_card_not_present_policy",
    "pci_dss_and_incident_response_assessment",
    "transaction_retention_and_dispute_controls",
    "lesotho_multi_merchant_acquiring_authority",
)


def release_assessment(db, *, merchant_id, application_id):
    readiness=sandbox_readiness(db,merchant_id=merchant_id,application_id=application_id)
    checks=dict(readiness["checks"])
    checks["executable_registry_isolated"]="pass" if set(PROVIDER_BUILDERS)=={"mpesa"} else "blocked"
    app=ProviderConfiguration
    gateway=GatewayProviderConfiguration
    unsafe_app=db.scalar(select(func.count()).select_from(app).where(
        func.lower(func.trim(app.provider))=="iveri",
        or_(app.provider!="iveri",app.application_id.is_(None),app.enabled.is_(True),
            app.environment!="sandbox",app.mode!="disabled")))
    unsafe_gateway=db.scalar(select(func.count()).select_from(gateway).where(
        func.lower(func.trim(gateway.provider))=="iveri",
        or_(gateway.provider!="iveri",gateway.enabled.is_(True),gateway.active.is_(True),
            gateway.environment!="sandbox",gateway.mode!="disabled")))
    checks["stored_provider_isolation"]="pass" if not unsafe_app and not unsafe_gateway else "blocked"
    local_blockers=sorted(k for k,v in checks.items() if v!="pass")
    evidence=readiness["current_revision_evidence"]
    external=[]
    for requirement in readiness["external_requirements"]:
        counts=evidence[requirement]
        if counts["rejected"]:
            state="rejected_evidence_present"
        elif counts["submitted"]:
            state="internal_review_pending"
        elif counts["reviewed"]:
            state="internally_reviewed_only"
        else:
            state="evidence_missing"
        external.append({"requirement":requirement,"internal_state":state,"externally_verified":False})
    external.extend({"requirement":k,"internal_state":"external_assessment_required","externally_verified":False}
        for k in ADDITIONAL_BLOCKERS)
    return {"schema_version":1,"local_checks":checks,"local_blockers":local_blockers,
        "local_configuration_ready":not local_blockers,"external_blockers":external,
        "release_decision":"no_go","provider_certified":False,"test_transaction_authorized":False,
        "dispatch_enabled":False,"posting_enabled":False,"live_enabled":False}
