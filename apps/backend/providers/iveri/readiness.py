"""Local readiness checks only; never contact an acquiring gateway."""
from datetime import datetime, timezone
from sqlalchemy import select, func
from database.models import ProviderConfiguration
from database.models.iveri import IVeriCertificationRecord
from services.collection_drafts import _scope
from .credential_binding import require_key, open_credentials, credential_revision
from .authentication import prepare_signed_enquiry


def sandbox_readiness(db, *, merchant_id: str, application_id: str):
    checks = {"active_test_application": "pass" if db.scalar(_scope(merchant_id,application_id)) is not None else "blocked"}
    revision = None
    try:
        require_key()
        checks["dedicated_encryption_key"] = "pass"
    except ValueError:
        checks["dedicated_encryption_key"] = "blocked"
    rows = db.scalars(select(ProviderConfiguration).where(
        ProviderConfiguration.provider == "iveri",
        ProviderConfiguration.merchant_id == merchant_id,
        ProviderConfiguration.application_id == application_id)).all()
    row = rows[0] if len(rows) == 1 else None
    checks["configuration_scope"] = "pass" if row else "blocked"
    disabled = bool(row and row.environment == "sandbox" and row.mode == "disabled" and row.enabled is False)
    checks["dispatch_disabled"] = "pass" if disabled else "blocked"
    checks["scoped_credentials"] = "blocked"
    checks["local_digest_preparation"] = "blocked"
    if (disabled and row.api_key_ciphertext and checks["dedicated_encryption_key"] == "pass"
            and checks["active_test_application"] == "pass"):
        try:
            credentials = open_credentials(row.api_key_ciphertext, merchant_id=merchant_id,
                                           application_id=application_id)
            checks["scoped_credentials"] = "pass"
            prepared = prepare_signed_enquiry(credentials, reference="readiness-fixture",
                                               now=datetime.now(timezone.utc))
            if not prepared.dispatch_enabled and len(prepared.digest) == 64:
                checks["local_digest_preparation"] = "pass"
                revision = credential_revision(row.api_key_ciphertext)
        except (ValueError, TypeError):
            pass
    requirements = {
                "acquirer_merchant_agreement": "unverified",
                "lsl_currency_support": "unverified",
                "digest_header_contract": "unverified",
                "provider_test_credentials_validity": "unverified",
                "provider_callback_authentication": "unverified",
                "provider_fee_schedule": "unverified",
                "sandbox_end_to_end_certification": "unverified"
    }
    # Evidence counts are internal review bookkeeping, never proof of the requirement.
    evidence = {key:{"submitted":0,"reviewed":0,"rejected":0} for key in requirements}
    if revision is not None:
        rows=db.execute(select(IVeriCertificationRecord.requirement,IVeriCertificationRecord.status,func.count())
            .where(IVeriCertificationRecord.application_id==application_id,
                IVeriCertificationRecord.credential_revision==revision)
            .group_by(IVeriCertificationRecord.requirement,IVeriCertificationRecord.status)).all()
        for requirement,status,count in rows:
            if requirement in evidence and status in evidence[requirement]:
                evidence[requirement][status]=count
    return {"checks":checks,"local_ready":all(v=="pass" for v in checks.values()),
            "external_requirements":requirements,"current_revision_evidence":evidence,
            "provider_certified":False,"test_transaction_authorized":False,
            "network_ready": False, "dispatch_enabled": False,
            "posting_enabled": False, "live_enabled": False}
