"""Administrative configuration only. Does not enable routing or issue API keys."""
from uuid import UUID
from decimal import Decimal
from datetime import datetime, timedelta, timezone
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from starlette.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, SecretStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from database.config.config import settings
from database.models import Application, AuditLog, Merchant, ProviderConfiguration, User
from database.session import get_db
from routers.merchant_network_admin import _network_admin
from providers.iveri.credential_binding import seal_credentials, open_credentials, credential_revision
from database.models.iveri import IVeriCertificationRecord
from services.audit import write_audit
from providers.iveri.config import IVeriTestConfig
from providers.iveri.authentication import DigestCredentials

class CredentialRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        async def guarded(request: Request):
            try:
                response = await handler(request)
            except RequestValidationError:
                response = JSONResponse(status_code=422, content={"detail": "Invalid test configuration"})
            except HTTPException:
                raise
            except Exception:
                # Never send exception text (including SQL parameters) to global logging.
                response = JSONResponse(status_code=500, content={"detail": "Configuration operation failed"})
            response.headers["Cache-Control"] = "no-store"
            return response
        return guarded


router = APIRouter(prefix="/admin/iveri", tags=["iVeri test configuration"], route_class=CredentialRoute)


class TestConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    certificate_id: UUID
    test_application_id: UUID
    digest_secret: SecretStr = Field(min_length=1, max_length=512)


def _application(db, merchant_id, application_id):
    app = db.scalar(select(Application).join(Merchant, Merchant.id == Application.merchant_id)
        .where(Application.id == application_id, Application.merchant_id == merchant_id,
               Application.environment == "test", Merchant.status == "active").with_for_update())
    if app is None:
        raise HTTPException(404, "Test application not found")
    return app


def _configuration(db, merchant_id, application_id):
    rows = db.scalars(select(ProviderConfiguration).where(
        ProviderConfiguration.provider == "iveri",
        ProviderConfiguration.merchant_id == merchant_id,
        ProviderConfiguration.application_id == application_id).with_for_update().execution_options(populate_existing=True)).all()
    if len(rows)>1:
        raise HTTPException(409,"Ambiguous test configuration")
    return rows[0] if rows else None


def _summary(row):
    isolated = bool(row and row.environment=="sandbox" and row.mode=="disabled" and row.enabled is False)
    return {"configured": row is not None, "environment": "sandbox", "configuration_isolated":isolated,
            "has_credentials": bool(row and row.api_key_ciphertext),
            "dispatch_enabled": False, "live_enabled": False}


@router.get("/merchants/{merchant_id}/applications/{application_id}")
def retrieve(merchant_id: str, application_id: str, db: Session = Depends(get_db),
             user: User = Depends(_network_admin)):
    _application(db, merchant_id, application_id)
    return _summary(_configuration(db, merchant_id, application_id))


@router.put("/merchants/{merchant_id}/applications/{application_id}")
def provision(merchant_id: str, application_id: str, data: TestConfiguration,
              db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    app = _application(db, merchant_id, application_id)
    if app.status != "active":
        raise HTTPException(409, "Active test application required")
    # Do not use the crypto helper's fallback to the authentication signing key.
    if not settings.DATA_ENCRYPTION_KEY or len(settings.DATA_ENCRYPTION_KEY) < 32 or settings.DATA_ENCRYPTION_KEY == settings.SECRET_KEY:
        raise HTTPException(503, "Dedicated data encryption key required")
    try:
        cfg = IVeriTestConfig(str(data.certificate_id), str(data.test_application_id))
        credentials = DigestCredentials(cfg, data.digest_secret.get_secret_value())
        encrypted = seal_credentials(credentials, merchant_id=merchant_id, application_id=application_id)
    except ValueError:
        raise HTTPException(422, "Invalid test configuration") from None
    row = _configuration(db, merchant_id, application_id)
    if row is None:
        row = ProviderConfiguration(merchant_id=merchant_id, application_id=application_id,
                                    provider="iveri")
    row.environment = "sandbox"
    row.mode = "disabled"
    row.enabled = False
    row.market = "iveri"
    row.country = "LES"
    row.currency = "LSL"
    row.service_provider_code = None
    row.origin = None
    row.public_key = None
    row.api_key_ciphertext = encrypted
    row.metadata_json = {"purpose": "test_configuration_only"}
    db.add(row)
    db.flush()
    write_audit(db, actor_type="user", actor_id=user.id, action="iveri.test_configuration.saved",
                resource_type="provider_configuration", resource_id=row.id, merchant_id=merchant_id,
                metadata={"application_id": application_id, "dispatch_enabled": False})
    db.commit()
    return _summary(row)


@router.delete("/merchants/{merchant_id}/applications/{application_id}")
def revoke(merchant_id: str, application_id: str, db: Session = Depends(get_db),
           user: User = Depends(_network_admin)):
    _application(db, merchant_id, application_id)
    row = _configuration(db, merchant_id, application_id)
    if row:
        row.api_key_ciphertext = None
        row.enabled = False
        row.mode = "disabled"
        row.environment = "sandbox"
        row.service_provider_code = None
        row.origin = None
        row.public_key = None
        row.metadata_json = {"purpose":"test_configuration_only"}
        write_audit(db, actor_type="user", actor_id=user.id, action="iveri.test_configuration.revoked",
                    resource_type="provider_configuration", resource_id=row.id,
                    merchant_id=merchant_id, metadata={"application_id": application_id})
        db.commit()
    return _summary(row)


class PrepareDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    estimated_provider_cost: Decimal = Field(ge=0, max_digits=10, decimal_places=2)


@router.post("/merchants/{merchant_id}/applications/{application_id}/drafts/{draft_id}/prepare")
def prepare_draft(merchant_id: str, application_id: str, draft_id: str, data: PrepareDraft,
                  db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    from providers.iveri.preparation import prepare_test_attempt
    try:
        result = prepare_test_attempt(db, merchant_id=merchant_id, application_id=application_id,
            draft_id=draft_id, estimated_provider_cost=data.estimated_provider_cost)
        write_audit(db, actor_type="user", actor_id=str(user.id), action="iveri.draft.prepared",
            resource_type="iveri_transaction_draft", resource_id=draft_id, merchant_id=merchant_id,
            metadata={"attempt_id":result["attempt_id"],"dispatch_enabled":False})
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409, "Test preparation unavailable or conflicting terms") from None


@router.get("/merchants/{merchant_id}/applications/{application_id}/readiness")
def readiness(merchant_id: str, application_id: str, db: Session = Depends(get_db),
              user: User = Depends(_network_admin)):
    from providers.iveri.readiness import sandbox_readiness
    _application(db, merchant_id, application_id)
    return sandbox_readiness(db, merchant_id=merchant_id, application_id=application_id)


Requirement = Literal["acquirer_merchant_agreement","lsl_currency_support","digest_header_contract",
    "provider_test_credentials_validity","provider_callback_authentication","provider_fee_schedule",
    "sandbox_end_to_end_certification"]


class CertificationSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requirement: Requirement
    evidence_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class CertificationReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["reviewed","rejected"]


def _cert_revision(db, merchant_id, application_id):
    app = _application(db, merchant_id, application_id)
    if app.status != "active":
        raise HTTPException(409, "Active test application required")
    row = _configuration(db, merchant_id, application_id)
    if not row or not row.api_key_ciphertext or row.environment != "sandbox" or row.mode != "disabled" or row.enabled:
        raise HTTPException(409, "Disabled scoped test configuration required")
    try:
        open_credentials(row.api_key_ciphertext, merchant_id=merchant_id, application_id=application_id)
        return credential_revision(row.api_key_ciphertext)
    except ValueError:
        raise HTTPException(409, "Invalid test configuration") from None


def _cert_payload(row, revision):
    return {"id":row.id,"requirement":row.requirement,"evidence_sha256":row.evidence_sha256,
        "status":row.status,"current_revision":row.credential_revision == revision,
        "provider_certified":False,"dispatch_enabled":False,"posting_enabled":False}


CERT_PATH = "/merchants/{merchant_id}/applications/{application_id}/certification"


@router.get(CERT_PATH)
def certification_records(merchant_id: str, application_id: str, db: Session = Depends(get_db),
                          user: User = Depends(_network_admin)):
    revision = _cert_revision(db,merchant_id,application_id)
    rows = db.scalars(select(IVeriCertificationRecord).where(
        IVeriCertificationRecord.application_id == application_id
    ).order_by(IVeriCertificationRecord.created_at.desc(),IVeriCertificationRecord.id).limit(100))
    return [_cert_payload(row,revision) for row in rows]


@router.post(CERT_PATH,status_code=201)
def submit_certification(merchant_id: str, application_id: str, data: CertificationSubmission,
                         db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    revision = _cert_revision(db,merchant_id,application_id)
    model = IVeriCertificationRecord
    if db.scalar(select(model).where(model.application_id == application_id,
        model.credential_revision == revision, model.requirement == data.requirement,
        model.evidence_sha256 == data.evidence_sha256)):
        raise HTTPException(409,"Evidence already submitted")
    row = model(application_id=application_id,credential_revision=revision,
        requirement=data.requirement,evidence_sha256=data.evidence_sha256,
        submitted_by=str(user.id),status="submitted")
    db.add(row); db.flush()
    write_audit(db,actor_type="user",actor_id=str(user.id),action="iveri.certification.submitted",
        resource_type="iveri_certification",resource_id=row.id,merchant_id=merchant_id,
        metadata={"requirement":row.requirement})
    db.commit()
    return _cert_payload(row,revision)


@router.post(CERT_PATH+"/{record_id}/review")
def review_certification(merchant_id: str, application_id: str, record_id: str, data: CertificationReview,
                         db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    revision = _cert_revision(db,merchant_id,application_id)
    row = db.scalar(select(IVeriCertificationRecord).where(
        IVeriCertificationRecord.id == record_id,
        IVeriCertificationRecord.application_id == application_id).with_for_update())
    if row is None:
        raise HTTPException(404,"Evidence not found")
    if row.status != "submitted" or row.submitted_by == str(user.id) or row.credential_revision != revision:
        raise HTTPException(409,"Independent review of current evidence required")
    row.status = data.decision
    row.reviewed_by = str(user.id)
    row.reviewed_at = datetime.now(timezone.utc)
    write_audit(db,actor_type="user",actor_id=str(user.id),action="iveri.certification.reviewed",
        resource_type="iveri_certification",resource_id=row.id,merchant_id=merchant_id,
        metadata={"decision":data.decision})
    db.commit()
    return _cert_payload(row,revision)


@router.get("/merchants/{merchant_id}/applications/{application_id}/release-assessment")
def release_assessment_route(merchant_id: str, application_id: str, db: Session = Depends(get_db),
                             user: User = Depends(_network_admin)):
    from providers.iveri.release_gate import release_assessment
    _application(db, merchant_id, application_id)
    return release_assessment(db,merchant_id=merchant_id,application_id=application_id)


from providers.iveri import environment_profiles as profiles

PROFILE_PATH="/merchants/{merchant_id}/applications/{application_id}/environment-profiles/{environment}"


class RevokeProfile(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_version: int=Field(gt=0,le=2147483646,strict=True)


@router.get(PROFILE_PATH)
def retrieve_profile(merchant_id: str, application_id: str, environment: profiles.Environment,
                     db: Session=Depends(get_db), user: User=Depends(_network_admin)):
    try:
        row=profiles.scope(db,merchant_id,application_id,environment,active=False)
        return profiles.summary(row,environment,merchant_id)
    except LookupError:
        raise HTTPException(404,"Application unavailable") from None
    except ValueError:
        raise HTTPException(409,"Profile unavailable") from None


@router.put(PROFILE_PATH)
def save_environment_profile(merchant_id: str, application_id: str, environment: profiles.Environment,
                            data: profiles.ProfileInput | profiles.PendingCertificate | profiles.CompletePending,
                             db: Session=Depends(get_db), user: User=Depends(_network_admin)):
    try:
        result=profiles.save_profile(db,merchant_id=merchant_id,application_id=application_id,environment=environment,data=data)
        action = ("iveri.environment_profile.pending_certificate" if isinstance(data, profiles.PendingCertificate)
                  else "iveri.environment_profile.staged")
        write_audit(db,actor_type="user",actor_id=str(user.id),action=action,
            resource_type="iveri_environment_profile",resource_id=application_id,merchant_id=merchant_id,
            metadata={"environment":environment,"version":result["version"],"dispatch_enabled":False})
        db.commit()
        return result
    except LookupError:
        db.rollback()
        raise HTTPException(404,"Application unavailable") from None
    except ValueError:
        db.rollback()
        raise HTTPException(409,"Profile rejected: check configuration, encryption and version") from None


@router.post(PROFILE_PATH+"/revoke")
def revoke_environment_profile(merchant_id: str, application_id: str, environment: profiles.Environment,
                              data: RevokeProfile, db: Session=Depends(get_db), user: User=Depends(_network_admin)):
    try:
        result=profiles.revoke_profile(db,merchant_id=merchant_id,application_id=application_id,
            environment=environment,expected_version=data.expected_version)
        write_audit(db,actor_type="user",actor_id=str(user.id),action="iveri.environment_profile.revoked",
            resource_type="iveri_environment_profile",resource_id=application_id,merchant_id=merchant_id,
            metadata={"environment":environment,"version":result["version"]})
        db.commit()
        return result
    except LookupError:
        db.rollback()
        raise HTTPException(404,"Application unavailable") from None
    except ValueError:
        db.rollback()
        raise HTTPException(409,"Profile unavailable or stale") from None


# This is a shared gateway transport diagnostic, not a credential or payment test.
class TransportProbeRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    confirm_transport_only: Literal[True]


@router.post(PROFILE_PATH+"/transport-probe")
def probe_environment_transport(merchant_id: str, application_id: str, environment: profiles.Environment,
                                data: TransportProbeRequest, db: Session=Depends(get_db),
                                user: User=Depends(_network_admin)):
    from providers.iveri import connectivity_probe
    from providers.iveri.contracts import NEDBANK_PORTAL, TRANSACTION_PATH

    # Reserve one attempt per merchant per minute across both environments.
    # The scope locks serialize reservations on PostgreSQL; commit before I/O.
    action="iveri.environment_transport.probe"
    try:
        profiles.scope(db,merchant_id,application_id,environment)
    except LookupError:
        db.rollback()
        raise HTTPException(404,"Application unavailable") from None
    except ValueError:
        db.rollback()
        raise HTTPException(409,"Profile scope unavailable") from None
    now=datetime.now(timezone.utc)
    recent=db.scalar(select(AuditLog.id).where(AuditLog.merchant_id==merchant_id,
        AuditLog.action==action,AuditLog.created_at>=now-timedelta(seconds=60)).limit(1))
    if recent:
        db.rollback()
        raise HTTPException(429,"Transport probe cooldown; retry after one minute",headers={"Retry-After":"60"})
    audit=write_audit(db,actor_type="user",actor_id=str(user.id),action=action,
        resource_type="iveri_environment_transport",resource_id=application_id,merchant_id=merchant_id,
        metadata={"environment":environment,"method":"HEAD","outcome":"started"})
    audit_id=audit.id
    db.commit()

    # No credentials, user-defined endpoint, redirects, request body or payment commands.
    try:
        result=connectivity_probe.tls_probe()
        code=result.http_status
        if result.outcome=="https_reachable" and type(code) is int and 200<=code<=599:
            outcome="https_reachable"
        else:
            outcome="transport_unavailable"
            code=None
    except Exception:
        outcome="transport_unavailable"
        code=None
    observed_at=datetime.now(timezone.utc).isoformat()
    audit=db.get(AuditLog,audit_id)
    if audit is None:
        raise HTTPException(500,"Transport evidence unavailable")
    audit.metadata_json={"environment":environment,"method":"HEAD","outcome":outcome,
        "http_status":code,"observed_at":observed_at,"authentication_verified":False}
    db.commit()
    return {"schema_version":1,"environment":environment,"shared_gateway":True,
        "endpoint":NEDBANK_PORTAL+TRANSACTION_PATH,"method":"HEAD","outcome":outcome,
        "http_status":code,"observed_at":observed_at,"audit_id":audit_id,
        "transport_reachable":outcome=="https_reachable","authentication_verified":False,
        "provider_certified":False,"execution_authorized":False,"dispatch_enabled":False,
        "posting_enabled":False,"live_enabled":False}


class SandboxAuthenticationRehearsal(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_version: int=Field(gt=0,le=2147483647,strict=True)
    confirm_offline_only: Literal[True]


@router.post(PROFILE_PATH+"/authentication-rehearsal")
def sandbox_authentication_rehearsal(merchant_id: str, application_id: str, environment: profiles.Environment,
                                     data: SandboxAuthenticationRehearsal, db: Session=Depends(get_db),
                                     user: User=Depends(_network_admin)):
    now=datetime.now(timezone.utc)
    try:
        result=profiles.rehearse_sandbox_authentication(db,merchant_id=merchant_id,
            application_id=application_id,environment=environment,expected_version=data.expected_version,now=now)
        audit=write_audit(db,actor_type="user",actor_id=str(user.id),
            action="iveri.sandbox_authentication.rehearsed",resource_type="iveri_environment_profile",
            resource_id=application_id,merchant_id=merchant_id,
            metadata={"environment":"sandbox","profile_version":result["profile_version"],
                "authentication":result["authentication"],"outcome":result["outcome"],
                "network_request_sent":False,"authentication_verified":False})
        audit_id=audit.id
        db.commit()
        return {**result,"observed_at":now.isoformat(),"audit_id":audit_id}
    except LookupError:
        db.rollback()
        raise HTTPException(404,"Application unavailable") from None
    except ValueError:
        db.rollback()
        raise HTTPException(409,"Offline rehearsal requires a current valid sandbox profile") from None


class OfflineSuiteRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    confirm_synthetic_only: Literal[True]


SUITE_ACTION="iveri.sandbox_suite.completed"


def _suite_scope(db,merchant_id,application_id,environment):
    if environment!="sandbox":
        raise HTTPException(409,"Synthetic suite is sandbox only")
    try:
        profiles.scope(db,merchant_id,application_id,environment)
    except LookupError:
        raise HTTPException(404,"Application unavailable") from None
    except ValueError:
        raise HTTPException(409,"Application scope unavailable") from None


@router.post(PROFILE_PATH+"/transaction-suite")
def sandbox_transaction_suite(merchant_id: str, application_id: str, environment: profiles.Environment,
                              data: OfflineSuiteRequest, db: Session=Depends(get_db),
                              user: User=Depends(_network_admin)):
    from providers.iveri.sandbox_suite import run_suite
    _suite_scope(db,merchant_id,application_id,environment)
    now=datetime.now(timezone.utc)
    result=run_suite(now)
    audit=write_audit(db,actor_type="user",actor_id=str(user.id),action=SUITE_ACTION,
        resource_type="iveri_environment_profile",resource_id=application_id,merchant_id=merchant_id,
        metadata={"suite_version":result["suite_version"],"source":"offline_fixture",
            "environment":"sandbox","passed":result["passed"],"total":result["total"],
            "observed_at":now.isoformat(),"network_request_sent":False})
    audit_id=audit.id
    db.commit()
    return {**result,"audit_id":audit_id,"observed_at":now.isoformat()}


@router.get(PROFILE_PATH+"/transaction-suite")
def sandbox_transaction_suite_history(merchant_id: str, application_id: str, environment: profiles.Environment,
                                      db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    from providers.iveri.sandbox_suite import SUITE_VERSION, CASE_NAMES
    _suite_scope(db,merchant_id,application_id,environment)
    rows=db.scalars(select(AuditLog).where(AuditLog.merchant_id==merchant_id,
        AuditLog.resource_id==application_id,AuditLog.resource_type=="iveri_environment_profile",
        AuditLog.action==SUITE_ACTION).order_by(AuditLog.created_at.desc(),AuditLog.id.desc()).limit(20)).all()
    history=[]
    for row in rows:
        meta=row.metadata_json
        if (not isinstance(meta,dict) or meta.get("source")!="offline_fixture"
                or meta.get("environment")!="sandbox" or meta.get("suite_version")!=SUITE_VERSION
                or meta.get("network_request_sent") is not False
                or type(meta.get("passed")) is not int or meta.get("total")!=len(CASE_NAMES)
                or not 0<=meta["passed"]<=len(CASE_NAMES)):
            continue
        stamp=row.created_at
        if stamp.tzinfo is None:
            stamp=stamp.replace(tzinfo=timezone.utc)
        history.append({"audit_id":row.id,"observed_at":stamp.isoformat(),
            "passed":meta["passed"],"total":len(CASE_NAMES),"suite_version":SUITE_VERSION})
    return {"source":"offline_fixture","environment":"sandbox","history":history,
        "network_request_sent":False,"provider_certified":False,"execution_authorized":False,
        "dispatch_enabled":False,"posting_enabled":False,"live_enabled":False}


@router.get(PROFILE_PATH+"/operations")
def environment_operations(merchant_id: str, application_id: str, environment: profiles.Environment,
                           db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    from providers.iveri.operations_monitor import operational_snapshot
    try:
        return operational_snapshot(db,merchant_id=merchant_id,application_id=application_id,environment=environment)
    except LookupError:
        raise HTTPException(404,"Application unavailable") from None
    except ValueError:
        raise HTTPException(409,"Operational snapshot unavailable") from None


LOAN_HOLDS_PATH="/merchants/{merchant_id}/applications/{application_id}/loan-holds"


class LoanHoldTransition(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_version: int=Field(ge=0,le=1,strict=True)
    event: Literal["review_required","cancelled_offline"]
    reason: Literal["unknown_outcome","conflicting_evidence","operator_cancelled"]
    confirm_offline_only: Literal[True]


@router.get(LOAN_HOLDS_PATH)
def loan_hold_lifecycles(merchant_id: str, application_id: str,
                         limit: int=100, offset: int=0,
                         db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    from services.loan_repayment_holds import list_loan_lifecycles
    _application(db,merchant_id,application_id)
    try:
        return list_loan_lifecycles(db,merchant_id=merchant_id,application_id=application_id,
            limit=limit,offset=offset)
    except ValueError:
        raise HTTPException(409,"Loan lifecycle listing unavailable") from None


@router.post(LOAN_HOLDS_PATH+"/{hold_id}/transition")
def transition_loan_hold(merchant_id: str, application_id: str, hold_id: UUID,
                         data: LoanHoldTransition, db: Session=Depends(get_db),
                         user: User=Depends(_network_admin)):
    from services.loan_repayment_holds import transition_loan_fixture
    _application(db,merchant_id,application_id)
    try:
        result=transition_loan_fixture(db,merchant_id=merchant_id,application_id=application_id,
            hold_id=str(hold_id),expected_version=data.expected_version,event=data.event,reason=data.reason)
        write_audit(db,actor_type="user",actor_id=str(user.id),action="iveri.loan_hold.transitioned",
            resource_type="loan_repayment_hold",resource_id=str(hold_id),merchant_id=merchant_id,
            metadata={"event":data.event,"reason":data.reason,"lifecycle_version":result["lifecycle_version"],
                "loan_hold_released":False,"dispatch_enabled":False})
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409,"Loan hold unavailable or lifecycle conflict") from None


class SandboxGatewayEnquiry(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_version: int=Field(gt=0,le=2147483647,strict=True)
    reference: str=Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")
    confirm_acquirer_test_application: Literal[True]
    confirm_legacy_authentication: Literal[True]
    confirm_readonly_only: Literal[True]


@router.post(PROFILE_PATH+"/gateway-enquiry")
def sandbox_gateway_enquiry(merchant_id: str, application_id: str, environment: profiles.Environment,
                           data: SandboxGatewayEnquiry, db: Session=Depends(get_db),
                           user: User=Depends(_network_admin)):
    """Explicit one-shot read-only status request, never a payment command."""
    from providers.iveri import connectivity_probe
    if not settings.IVERI_SANDBOX_READONLY_ENABLED:
        raise HTTPException(409,"Sandbox gateway enquiries are disabled")
    if environment!="sandbox":
        raise HTTPException(409,"Only sandbox gateway enquiries are supported")
    action="iveri.sandbox_gateway.enquiry"
    try:
        row=profiles.scope(db,merchant_id,application_id,environment)
        if row is None or row.state!="staged" or row.version!=data.expected_version:
            raise ValueError("Current sandbox profile required")
        profile=profiles._decode(row,merchant_id)
        if profile.authentication!="legacy":
            raise ValueError("Confirmed legacy authentication required; no digest fallback")
        cfg=IVeriTestConfig(str(profile.certificate_id),str(profile.provider_application_id))
        now=datetime.now(timezone.utc)
        if db.scalar(select(AuditLog.id).where(AuditLog.merchant_id==merchant_id,
                AuditLog.action==action,AuditLog.created_at>=now-timedelta(seconds=60)).limit(1)):
            raise HTTPException(429,"Sandbox enquiry cooldown",headers={"Retry-After":"60"})
        audit=write_audit(db,actor_type="user",actor_id=str(user.id),action=action,
            resource_type="iveri_environment_profile",resource_id=application_id,merchant_id=merchant_id,
            metadata={"environment":"sandbox","profile_version":row.version,"outcome":"started",
                "command":"TransactionStatus","authentication":"legacy","posting_enabled":False})
        audit_id=audit.id
        db.commit()
    except LookupError:
        db.rollback()
        raise HTTPException(404,"Application unavailable") from None
    except ValueError:
        db.rollback()
        raise HTTPException(409,"Current valid legacy sandbox profile required") from None
    except HTTPException:
        db.rollback()
        raise

    # Only allowlisted diagnostic fields are retained; no raw body or credentials.
    gateway_evidence=None
    try:
        result=connectivity_probe.legacy_test_enquiry(cfg,reference=data.reference,
            operator_confirmed_test=True,legacy_confirmed=True)
        gateway_evidence=getattr(result,'gateway_evidence',None)
        outcome=result.outcome
        if outcome not in ("correlated_test_response","http_review_required","response_review_required","transport_unavailable"):
            outcome="response_review_required"
        code=result.http_status
        if type(code) is not int or not 200<=code<=599:
            code=None
        if outcome=="correlated_test_response" and code!=200:
            outcome="response_review_required"
    except Exception:
        outcome="transport_unavailable"
        code=None
    audit=db.get(AuditLog,audit_id)
    if audit is None:
        raise HTTPException(500,"Sandbox enquiry evidence unavailable")
    observed_at=datetime.now(timezone.utc).isoformat()
    audit.metadata_json={**audit.metadata_json,"outcome":outcome,"http_status":code,"observed_at":observed_at,"gateway_evidence":gateway_evidence}
    db.commit()
    return {"schema_version":1,"source":"sandbox_readonly_gateway_enquiry","environment":"sandbox",
        "profile_version":data.expected_version,"authentication":"legacy","command":"TransactionStatus",
        "outcome":outcome,"http_status":code,"observed_at":observed_at,"audit_id":audit_id,
        "gateway_evidence":gateway_evidence,"correlated_response":outcome=="correlated_test_response","authentication_verified":False,
        "provider_certified":False,"payment_verified":False,"execution_authorized":False,
        "dispatch_enabled":False,"posting_enabled":False,"live_enabled":False}


class SandboxTokenizationRequest(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    expected_version: int=Field(gt=0,le=2147483647)
    expiry: str=Field(pattern=r"^(0[1-9]|1[0-2])[0-9]{2}$")
    confirm_acquirer_test_application: Literal[True]
    confirm_legacy_authentication: Literal[True]
    confirm_acquirer_test_instrument: Literal[True]
    retain_test_token: bool=False


TOKENIZATION_ACTION="iveri.sandbox_tokenization.attempt"


@router.post(PROFILE_PATH+"/tokenization-test")
def sandbox_tokenization_test(merchant_id: str, application_id: str, environment: profiles.Environment,
                              data: SandboxTokenizationRequest, db: Session=Depends(get_db),
                              user: User=Depends(_network_admin)):
    """Test-only operator evidence. No customer PAN input, reusable token output or financial dispatch."""
    from datetime import date
    from providers.iveri import tokenization
    from services import iveri_sandbox_tokens as vault
    from services.payment_customers import register_customer
    if environment!="sandbox" or settings.IVERI_SANDBOX_TOKENIZATION_ENABLED is not True:
        raise HTTPException(409,"Sandbox tokenization is disabled")
    try:
        row=profiles.scope(db,merchant_id,application_id,environment)
        if row is None or row.state!="staged" or row.version!=data.expected_version:
            raise ValueError("Current sandbox profile required")
        profile=profiles._decode(row,merchant_id)
        if profile.authentication!="legacy":
            raise ValueError("Approved legacy authentication required; no digest fallback")
        cfg=IVeriTestConfig(str(profile.certificate_id),str(profile.provider_application_id))
        tokenization._body(cfg,expiry=data.expiry,today=date.today())
        revision=credential_revision(row.ciphertext)
        now=datetime.now(timezone.utc)
        previous=db.scalars(select(AuditLog).where(AuditLog.merchant_id==merchant_id,
            AuditLog.action==TOKENIZATION_ACTION).order_by(AuditLog.created_at.desc()).limit(1)).first()
        if previous:
            metadata=previous.metadata_json or {}
            stamp=previous.created_at
            if stamp.tzinfo is None:
                stamp=stamp.replace(tzinfo=timezone.utc)
            if metadata.get("outcome")=="started":
                raise HTTPException(409,"Previous tokenization attempt requires manual review")
            if stamp>=now-timedelta(seconds=60):
                raise HTTPException(429,"Sandbox tokenization cooldown",headers={"Retry-After":"60"})
        customer_id=None
        if data.retain_test_token:
            customer=register_customer(db,merchant_id=merchant_id,application_id=application_id,
                key=vault.FIXTURE_CUSTOMER,external_reference=vault.FIXTURE_CUSTOMER)
            vault._fixture_customer(db,merchant_id,application_id,customer.id)
            customer_id=customer.id
        audit=write_audit(db,actor_type="user",actor_id=str(user.id),action=TOKENIZATION_ACTION,
            resource_type="iveri_environment_profile",resource_id=application_id,merchant_id=merchant_id,
            metadata={"environment":"sandbox","profile_version":row.version,"outcome":"started",
                "command":"PANToken","authentication":"legacy","dispatch_enabled":False,
                "retention_requested":data.retain_test_token})
        audit_id=audit.id
        db.commit()
    except LookupError:
        db.rollback()
        raise HTTPException(404,"Application unavailable") from None
    except ValueError:
        db.rollback()
        raise HTTPException(409,"Current valid legacy sandbox profile and test expiry required") from None
    except HTTPException:
        db.rollback()
        raise

    gateway_evidence=None
    try:
        result=tokenization.tokenize_approved_test_fixture(cfg,expiry=data.expiry,
            operator_confirmed_test=True,legacy_confirmed=True,acquirer_confirmed_test_instrument=True)
        gateway_evidence=getattr(result, 'gateway_evidence', None)
        outcome=result.outcome
        if outcome not in ("reported_test_token","review_required","uncorrelated_gateway_error","correlation_mismatch",
                           "http_review_required","response_review_required","transport_unavailable"):
            outcome="response_review_required"
        code=result.http_status
        if type(code) is not int or not 200<=code<=599:
            code=None
        if outcome=="reported_test_token" and (code!=200 or result.provider_code!="0"
                or result.token is None or result.request_id is None
                or result.config_binding!=tokenization.config_binding(cfg)):
            outcome="response_review_required"
        provider_code=None
        raw_code=result.provider_code
        if (code==200 and outcome in ("reported_test_token","review_required","uncorrelated_gateway_error")
                and isinstance(raw_code,str) and raw_code.isascii() and raw_code.isdecimal() and 1<=len(raw_code)<=4):
            provider_code=raw_code
        if outcome=="uncorrelated_gateway_error" and (provider_code is None or int(provider_code)==0):
            outcome="response_review_required"
            provider_code=None
    except Exception:
        outcome="transport_unavailable"
        code=None
        provider_code=None
    # Only explicitly requested, correlated fixed test tokens may be encrypted.
    # Re-lock the current profile after I/O; no stale credential evidence is retained.
    retained_id=None
    retention_status="not_requested" if not data.retain_test_token else "not_reported"
    if data.retain_test_token and outcome=="reported_test_token":
        try:
            with db.begin_nested():
                retained=vault.register_sandbox_token(db,merchant_id=merchant_id,
                    application_id=application_id,customer_id=customer_id,
                    expected_version=data.expected_version,expected_revision=revision,
                    evidence=result,today=date.today(),confirm_test_retention=True)
                retained_id=retained.id
            retention_status="retained"
        except Exception:
            # Savepoint rollback preserves the audit reservation and prevents partial retention.
            retained_id=None
            retention_status="review_required"
    audit=db.get(AuditLog,audit_id)
    if audit is None:
        raise HTTPException(500,"Tokenization evidence unavailable")
    observed_at=datetime.now(timezone.utc).isoformat()
    audit.metadata_json={**audit.metadata_json,"outcome":outcome,"http_status":code,"provider_code":provider_code,"observed_at":observed_at,
        "token_retained":retained_id is not None,"retention_status":retention_status,"retained_token_id":retained_id,
        "gateway_evidence":gateway_evidence}
    db.commit()
    return {"schema_version":1,"source":"sandbox_tokenization_test","environment":"sandbox",
        "profile_version":data.expected_version,"command":"PANToken","authentication":"legacy",
        "outcome":outcome,"http_status":code,"provider_code":provider_code,"observed_at":observed_at,"audit_id":audit_id,
        "gateway_evidence":gateway_evidence,
        "token_reported":outcome=="reported_test_token","token_retained":retained_id is not None,
        "retention_status":retention_status,"retained_token_id":retained_id,
        "authentication_verified":False,"provider_certified":False,"payment_authorized":False,
        "execution_authorized":False,"dispatch_enabled":False,"posting_enabled":False,"live_enabled":False}


class RevokeSandboxToken(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    expected_version: int=Field(ge=0,le=2147483646)


SANDBOX_TOKENS_PATH=PROFILE_PATH+"/sandbox-tokens"


def _sandbox_token_application(db,merchant_id,application_id,environment):
    if environment!="sandbox":
        raise HTTPException(409,"Sandbox tokens only")
    if db.scalar(select(Application.id).where(Application.id==application_id,
            Application.merchant_id==merchant_id,Application.environment=="test")) is None:
        raise HTTPException(404,"Application unavailable")


@router.get(SANDBOX_TOKENS_PATH)
def list_retained_sandbox_tokens(merchant_id: str,application_id: str,environment: profiles.Environment,
                                 db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    from database.models import PaymentToken,PaymentCustomer
    from services.iveri_sandbox_tokens import FIXTURE_CUSTOMER,STATE
    _sandbox_token_application(db,merchant_id,application_id,environment)
    rows=db.scalars(select(PaymentToken).join(PaymentCustomer,
        PaymentCustomer.id==PaymentToken.customer_id).where(
        PaymentToken.application_id==application_id,PaymentToken.state==STATE,
        PaymentCustomer.application_id==application_id,
        PaymentCustomer.external_reference==FIXTURE_CUSTOMER,
        PaymentCustomer.idempotency_key==FIXTURE_CUSTOMER)
        .order_by(PaymentToken.created_at.desc(),PaymentToken.id).limit(100)).all()
    # Metadata only. Presence in this list does not mean the token is usable or current.
    return {"environment":"sandbox","tokens":[{"id":r.id,"state":r.state,"version":r.version,
        "payment_enabled":False} for r in rows],"payment_enabled":False,"dispatch_enabled":False}


@router.post(SANDBOX_TOKENS_PATH+"/{token_id}/revoke")
def erase_retained_sandbox_token(merchant_id: str,application_id: str,environment: profiles.Environment,
                                 token_id: UUID,data: RevokeSandboxToken,db: Session=Depends(get_db),
                                 user: User=Depends(_network_admin)):
    from database.models import PaymentToken
    from services.iveri_sandbox_tokens import revoke_sandbox_token,STATE
    _sandbox_token_application(db,merchant_id,application_id,environment)
    row=db.scalar(select(PaymentToken).where(PaymentToken.id==str(token_id),
        PaymentToken.application_id==application_id,PaymentToken.state==STATE))
    if row is None:
        raise HTTPException(404,"Retained sandbox token unavailable")
    try:
        result=revoke_sandbox_token(db,merchant_id=merchant_id,application_id=application_id,
            customer_id=row.customer_id,public_token=row.public_token,expected_version=data.expected_version)
        write_audit(db,actor_type="user",actor_id=str(user.id),action="iveri.sandbox_token.revoked",
            resource_type="payment_token",resource_id=str(token_id),merchant_id=merchant_id,
            metadata={"environment":"sandbox","application_id":application_id,"version":result["version"],
                "payment_enabled":False})
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409,"Sandbox token lifecycle conflict") from None


# The evidence digest below describes local test terms only. It is never
# represented as cardholder consent or a bank-approved mandate.
class SandboxMandateRequest(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    token_id: str=Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
    expected_profile_version: int=Field(gt=0,le=2147483647)
    expected_token_version: int=Field(ge=0,le=2147483647)
    reference: str=Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")
    maximum_minor: int=Field(gt=0,le=100000)
    starts_on: str=Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    ends_on: str=Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    frequency: Literal["once","monthly"]
    confirm_synthetic_only: Literal[True]


class SandboxMandateAssessment(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    expected_profile_version: int=Field(gt=0,le=2147483647)
    expected_mandate_version: int=Field(ge=0,le=2147483647)
    amount_minor: int=Field(gt=0,le=100000)
    due_on: str=Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


SANDBOX_MANDATES_PATH=PROFILE_PATH+"/sandbox-mandates"


def _mandate_today():
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("Africa/Maseru")).date()


@router.get(SANDBOX_MANDATES_PATH)
def list_sandbox_mandates(merchant_id: str,application_id: str,environment: profiles.Environment,
                          db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    from database.models import CardConsent,PaymentToken,PaymentCustomer
    from services.iveri_sandbox_tokens import FIXTURE_CUSTOMER
    from services.iveri_sandbox_mandates import STATE,payload
    _sandbox_token_application(db,merchant_id,application_id,environment)
    # Only active sandbox drafts are listed; revocations remain in audit history.
    # Synthetic fixture consent rows are not part of this operator workspace.
    rows=db.scalars(select(CardConsent).join(PaymentToken,PaymentToken.id==CardConsent.token_id)
        .join(PaymentCustomer,PaymentCustomer.id==PaymentToken.customer_id).where(
        PaymentToken.application_id==application_id,PaymentCustomer.application_id==application_id,
        PaymentCustomer.external_reference==FIXTURE_CUSTOMER,
        PaymentCustomer.idempotency_key==FIXTURE_CUSTOMER,
        CardConsent.state==STATE)
        .order_by(CardConsent.created_at.desc(),CardConsent.id).limit(100)).all()
    return {"environment":"sandbox","today":_mandate_today().isoformat(),
        "mandates":[payload(r) for r in rows],"consent_verified":False,"payment_enabled":False}


@router.post(SANDBOX_MANDATES_PATH)
def create_sandbox_mandate(merchant_id: str,application_id: str,environment: profiles.Environment,
                            data: SandboxMandateRequest,db: Session=Depends(get_db),
                            user: User=Depends(_network_admin)):
    from datetime import date
    import hashlib,json
    from services.iveri_sandbox_mandates import stage_mandate
    _sandbox_token_application(db,merchant_id,application_id,environment)
    terms=data.model_dump()
    digest=hashlib.sha256(json.dumps({"purpose":"synthetic_mandate_terms_v1",
        "merchant_id":merchant_id,"application_id":application_id,"terms":terms},
        sort_keys=True,separators=(",",":")).encode("utf-8")).hexdigest()
    try:
        result=stage_mandate(db,merchant_id=merchant_id,application_id=application_id,
            **{**terms,"starts_on":date.fromisoformat(data.starts_on),
                "ends_on":date.fromisoformat(data.ends_on)},evidence_sha256=digest,today=_mandate_today())
        write_audit(db,actor_type="user",actor_id=str(user.id),action="iveri.sandbox_mandate.staged",
            resource_type="card_consent",resource_id=result["id"],merchant_id=merchant_id,
            metadata={"application_id":application_id,"environment":"sandbox",
                "consent_verified":False,"payment_enabled":False})
        db.commit()
        return result
    except (ValueError,LookupError):
        db.rollback()
        raise HTTPException(409,"Sandbox mandate terms or token unavailable") from None


@router.post(SANDBOX_MANDATES_PATH+"/{mandate_id}/assess")
def assess_sandbox_mandate(merchant_id: str,application_id: str,environment: profiles.Environment,
                           mandate_id: UUID,data: SandboxMandateAssessment,db: Session=Depends(get_db),
                           user: User=Depends(_network_admin)):
    from datetime import date
    from services.iveri_sandbox_mandates import inspect_mandate
    _sandbox_token_application(db,merchant_id,application_id,environment)
    try:
        result=inspect_mandate(db,merchant_id=merchant_id,application_id=application_id,
            mandate_id=str(mandate_id),**{**data.model_dump(),"due_on":date.fromisoformat(data.due_on)},
            today=_mandate_today())
        db.rollback() # read-only assessment; never reserve a collection
        return result
    except (ValueError,LookupError):
        db.rollback()
        raise HTTPException(409,"Sandbox terms assessment blocked") from None


@router.post(SANDBOX_MANDATES_PATH+"/{mandate_id}/revoke")
def revoke_sandbox_mandate(merchant_id: str,application_id: str,environment: profiles.Environment,
                           mandate_id: UUID,data: RevokeSandboxToken,db: Session=Depends(get_db),
                           user: User=Depends(_network_admin)):
    from services.iveri_sandbox_mandates import revoke_mandate
    _sandbox_token_application(db,merchant_id,application_id,environment)
    try:
        result=revoke_mandate(db,merchant_id=merchant_id,application_id=application_id,
            mandate_id=str(mandate_id),expected_version=data.expected_version)
        write_audit(db,actor_type="user",actor_id=str(user.id),action="iveri.sandbox_mandate.revoked",
            resource_type="card_consent",resource_id=str(mandate_id),merchant_id=merchant_id,
            metadata={"application_id":application_id,"environment":"sandbox",
                "version":result["version"],"payment_enabled":False})
        db.commit()
        return result
    except (ValueError,LookupError):
        db.rollback()
        raise HTTPException(409,"Sandbox mandate lifecycle conflict") from None


class SandboxScheduleRequest(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    expected_profile_version: int=Field(gt=0,le=2147483647)
    expected_mandate_version: int=Field(ge=0,le=2147483647)
    amount_minor: int=Field(gt=0,le=100000)
    confirm_synthetic_only: Literal[True]


class SandboxInstallmentHold(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    expected_profile_version: int=Field(gt=0,le=2147483647)
    expected_mandate_version: int=Field(ge=0,le=2147483647)
    expected_version: int=Field(ge=0,le=2147483646)
    confirm_local_hold_only: Literal[True]


SANDBOX_INSTALLMENTS_PATH=SANDBOX_MANDATES_PATH+"/{mandate_id}/installments"


@router.get(SANDBOX_INSTALLMENTS_PATH)
def list_sandbox_installments(merchant_id: str,application_id: str,environment: profiles.Environment,
                               mandate_id: UUID,db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    from database.models import CardConsent,CardInstallment,PaymentToken,PaymentCustomer
    from services.iveri_sandbox_tokens import FIXTURE_CUSTOMER
    from services.iveri_sandbox_installments import PLANNED,HELD,CANCELLED,_payload
    _sandbox_token_application(db,merchant_id,application_id,environment)
    mandate=db.scalar(select(CardConsent).join(PaymentToken,PaymentToken.id==CardConsent.token_id)
        .join(PaymentCustomer,PaymentCustomer.id==PaymentToken.customer_id).where(
        CardConsent.id==str(mandate_id),CardConsent.state.in_(("sandbox_test","revoked")),
        PaymentToken.application_id==application_id,PaymentCustomer.application_id==application_id,
        PaymentCustomer.external_reference==FIXTURE_CUSTOMER,PaymentCustomer.idempotency_key==FIXTURE_CUSTOMER,
        PaymentToken.state.in_(("sandbox_test","revoked"))))
    if mandate is None:
        raise HTTPException(404,"Sandbox mandate unavailable")
    items=db.scalars(select(CardInstallment).where(CardInstallment.consent_id==mandate.id,
        CardInstallment.state.in_((PLANNED,HELD,CANCELLED)),CardInstallment.draft_id.is_(None))
        .order_by(CardInstallment.due_on,CardInstallment.id).limit(14)).all()
    if len(items)>13:
        raise HTTPException(409,"Unexpected installment count")
    # Revoked sandbox mandate history remains inspectable by its known ID.
    return {"environment":"sandbox","mandate_id":mandate.id,"mandate_state":mandate.state,
        "today":_mandate_today().isoformat(),"installments":[_payload(i) for i in items],
        "execution_authorized":False,"dispatch_enabled":False,"posting_enabled":False}


@router.post(SANDBOX_INSTALLMENTS_PATH)
def generate_sandbox_installments(merchant_id: str,application_id: str,environment: profiles.Environment,
                                   mandate_id: UUID,data: SandboxScheduleRequest,db: Session=Depends(get_db),
                                   user: User=Depends(_network_admin)):
    from services.iveri_sandbox_installments import generate_schedule
    _sandbox_token_application(db,merchant_id,application_id,environment)
    try:
        today=_mandate_today()
        result=generate_schedule(db,merchant_id=merchant_id,application_id=application_id,
            mandate_id=str(mandate_id),today=today,**data.model_dump())
        write_audit(db,actor_type="user",actor_id=str(user.id),action="iveri.sandbox_schedule.generated",
            resource_type="card_consent",resource_id=str(mandate_id),merchant_id=merchant_id,
            metadata={"application_id":application_id,"environment":"sandbox","count":len(result),
                "execution_authorized":False})
        db.commit()
        return {"environment":"sandbox","mandate_id":str(mandate_id),"mandate_state":"sandbox_test",
            "today":today.isoformat(),"installments":result,"execution_authorized":False,
            "dispatch_enabled":False,"posting_enabled":False}
    except (ValueError,LookupError):
        db.rollback()
        raise HTTPException(409,"Sandbox schedule terms or period conflict") from None


@router.post(SANDBOX_INSTALLMENTS_PATH+"/{installment_id}/hold")
def hold_sandbox_installment(merchant_id: str,application_id: str,environment: profiles.Environment,
                              mandate_id: UUID,installment_id: UUID,data: SandboxInstallmentHold,
                              db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    from services.iveri_sandbox_installments import hold_due
    _sandbox_token_application(db,merchant_id,application_id,environment)
    try:
        result=hold_due(db,merchant_id=merchant_id,application_id=application_id,
            mandate_id=str(mandate_id),installment_id=str(installment_id),today=_mandate_today(),
            **data.model_dump(exclude={"confirm_local_hold_only"}))
        write_audit(db,actor_type="user",actor_id=str(user.id),action="iveri.sandbox_installment.held",
            resource_type="card_installment",resource_id=str(installment_id),merchant_id=merchant_id,
            metadata={"application_id":application_id,"mandate_id":str(mandate_id),
                "environment":"sandbox","version":result["version"],"execution_authorized":False})
        db.commit()
        return result
    except (ValueError,LookupError):
        db.rollback()
        raise HTTPException(409,"Sandbox installment hold blocked") from None


@router.post(SANDBOX_INSTALLMENTS_PATH+"/{installment_id}/cancel")
def cancel_sandbox_installment(merchant_id: str,application_id: str,environment: profiles.Environment,
                                mandate_id: UUID,installment_id: UUID,data: RevokeSandboxToken,
                                db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    from services.iveri_sandbox_installments import cancel_installment
    _sandbox_token_application(db,merchant_id,application_id,environment)
    try:
        result=cancel_installment(db,merchant_id=merchant_id,application_id=application_id,
            mandate_id=str(mandate_id),installment_id=str(installment_id),expected_version=data.expected_version)
        write_audit(db,actor_type="user",actor_id=str(user.id),action="iveri.sandbox_installment.cancelled",
            resource_type="card_installment",resource_id=str(installment_id),merchant_id=merchant_id,
            metadata={"application_id":application_id,"mandate_id":str(mandate_id),
                "environment":"sandbox","version":result["version"],"execution_authorized":False})
        db.commit()
        return result
    except (ValueError,LookupError):
        db.rollback()
        raise HTTPException(409,"Sandbox installment lifecycle conflict") from None


class SandboxRepaymentPreview(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    expected_profile_version: int=Field(gt=0,le=2147483647)
    expected_mandate_version: int=Field(ge=0,le=2147483647)
    expected_version: int=Field(ge=0,le=2147483646)
    outstanding_minor: int=Field(ge=0,le=9999999999)
    requested_minor: int=Field(gt=0,le=100000)
    assume_partial_permission: bool=False
    confirm_synthetic_only: Literal[True]


@router.post(SANDBOX_INSTALLMENTS_PATH+"/{installment_id}/repayment-preview")
def preview_sandbox_repayment(merchant_id: str,application_id: str,environment: profiles.Environment,
                              mandate_id: UUID,installment_id: UUID,data: SandboxRepaymentPreview,
                              db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    from services.iveri_sandbox_installments import preview_repayment
    _sandbox_token_application(db,merchant_id,application_id,environment)
    try:
        result=preview_repayment(db,merchant_id=merchant_id,application_id=application_id,
            mandate_id=str(mandate_id),installment_id=str(installment_id),today=_mandate_today(),
            **data.model_dump())
        db.rollback()
        return result
    except (ValueError,LookupError):
        db.rollback()
        raise HTTPException(409,"Sandbox repayment preview blocked") from None


class SandboxStoredRepaymentPreview(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    expected_profile_version: int=Field(gt=0,le=2147483647)
    expected_mandate_version: int=Field(ge=0,le=2147483647)
    expected_version: int=Field(ge=0,le=2147483646)
    loan_reference: str=Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
    expected_snapshot_version: int=Field(gt=0,le=2147483647)
    expected_snapshot_fingerprint: str=Field(pattern=r"^[0-9a-f]{64}$")
    requested_minor: int=Field(gt=0,le=100000)
    assume_partial_permission: bool=False
    confirm_synthetic_only: Literal[True]


@router.post(SANDBOX_INSTALLMENTS_PATH+"/{installment_id}/stored-repayment-preview")
def preview_stored_sandbox_repayment(merchant_id: str,application_id: str,environment: profiles.Environment,
                                      mandate_id: UUID,installment_id: UUID,data: SandboxStoredRepaymentPreview,
                                      db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    from services.iveri_sandbox_installments import preview_stored_repayment
    _sandbox_token_application(db,merchant_id,application_id,environment)
    try:
        result=preview_stored_repayment(db,merchant_id=merchant_id,application_id=application_id,
            mandate_id=str(mandate_id),installment_id=str(installment_id),today=_mandate_today(),
            **data.model_dump())
        db.rollback()
        return result
    except (ValueError,LookupError):
        db.rollback()
        raise HTTPException(409,"Stored sandbox repayment preview blocked") from None


class SandboxAuthorizationRequest(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    expected_profile_version: int=Field(gt=0,le=2147483647)
    expected_mandate_version: int=Field(ge=0,le=2147483647)
    partial_amount_allowed: bool
    confirm_synthetic_only: Literal[True]


SANDBOX_AUTHORIZATION_PATH=SANDBOX_MANDATES_PATH+"/{mandate_id}/authorization-evidence"


@router.post(SANDBOX_AUTHORIZATION_PATH)
def record_sandbox_authorization(merchant_id: str,application_id: str,environment: profiles.Environment,
                                 mandate_id: UUID,data: SandboxAuthorizationRequest,
                                 db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    from services.iveri_sandbox_authorization import record
    _sandbox_token_application(db,merchant_id,application_id,environment)
    try:
        result=record(db,merchant_id=merchant_id,application_id=application_id,
            mandate_id=str(mandate_id),today=_mandate_today(),**data.model_dump())
        write_audit(db,actor_type="user",actor_id=str(user.id),action="iveri.sandbox_authorization.recorded",
            resource_type="card_consent",resource_id=str(mandate_id),merchant_id=merchant_id,
            metadata={"application_id":application_id,"environment":"sandbox",
                "terms_sha256":result["terms_sha256"],"consent_verified":False,"execution_authorized":False})
        db.commit()
        return result
    except (ValueError,LookupError):
        db.rollback()
        raise HTTPException(409,"Sandbox authorization terms unavailable or conflicting") from None


@router.get(SANDBOX_AUTHORIZATION_PATH)
def read_sandbox_authorization(merchant_id: str,application_id: str,environment: profiles.Environment,
                               mandate_id: UUID,db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    from services.iveri_sandbox_authorization import history
    _sandbox_token_application(db,merchant_id,application_id,environment)
    result=history(db,application_id=application_id,mandate_id=str(mandate_id),today=_mandate_today())
    if result is None:
        raise HTTPException(404,"Sandbox authorization evidence unavailable")
    return result


class SandboxEvidenceBoundPreview(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    expected_profile_version: int=Field(gt=0,le=2147483647)
    expected_mandate_version: int=Field(ge=0,le=2147483647)
    expected_version: int=Field(ge=0,le=2147483646)
    expected_terms_sha256: str=Field(pattern=r"^[0-9a-f]{64}$")
    loan_reference: str=Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
    expected_snapshot_version: int=Field(gt=0,le=2147483647)
    expected_snapshot_fingerprint: str=Field(pattern=r"^[0-9a-f]{64}$")
    requested_minor: int=Field(gt=0,le=100000)
    confirm_synthetic_only: Literal[True]


@router.post(SANDBOX_INSTALLMENTS_PATH+"/{installment_id}/evidence-bound-preview")
def preview_sandbox_authorization(merchant_id: str,application_id: str,environment: profiles.Environment,
                                  mandate_id: UUID,installment_id: UUID,data: SandboxEvidenceBoundPreview,
                                  db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    from services.iveri_sandbox_authorization import preview
    _sandbox_token_application(db,merchant_id,application_id,environment)
    try:
        result=preview(db,merchant_id=merchant_id,application_id=application_id,
            mandate_id=str(mandate_id),installment_id=str(installment_id),today=_mandate_today(),**data.model_dump())
        db.rollback()
        return result
    except (ValueError,LookupError):
        db.rollback()
        raise HTTPException(409,"Evidence-bound sandbox preview blocked") from None


class SandboxDebitCertificationRequest(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    expected_version: int=Field(gt=0,le=2147483647)
    expiry: str=Field(pattern=r"^(0[1-9]|1[0-2])[0-9]{2}$")
    confirm_test_application: Literal[True]
    confirm_legacy_authentication: Literal[True]
    confirm_test_instrument: Literal[True]
    confirm_lsl_test_debit: Literal[True]


class TokenDebitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_version: int = Field(gt=0)
    token_id: str = Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
    token_version: int = Field(ge=0)
    confirm_test_application: Literal[True]
    confirm_legacy_authentication: Literal[True]
    confirm_test_instrument: Literal[True]
    confirm_lsl_test_debit: Literal[True]
    confirm_non_3ds_cit: Literal[True]


SANDBOX_DEBIT_ACTION="iveri.sandbox_debit_certification.attempt"
SANDBOX_DEBIT_PATH=PROFILE_PATH+"/debit-certification-test"


def _debit_test_summary(audit):
    m=audit.metadata_json or {}
    return {"schema_version":1,"source":"fixed_instrument_certification_test","environment":"sandbox",
        "audit_id":audit.id,"profile_version":m["profile_version"],"reference":m["reference"],
        "trace":m["trace"],"amount_minor":100,"currency":"LSL","outcome":m["outcome"],
        "http_status":m.get("http_status"),"provider_code":m.get("provider_code"),
        "observed_at":m.get("observed_at"),"gateway_evidence":m.get("gateway_evidence"),"payment_verified":False,"provider_certified":False,
        "execution_authorized":False,"retry_authorized":False,"posting_enabled":False,"live_enabled":False}


@router.post(SANDBOX_DEBIT_PATH)
def run_sandbox_debit_certification(merchant_id: str,application_id: str,environment: profiles.Environment,
                                    data: SandboxDebitCertificationRequest,db: Session=Depends(get_db),
                                    user: User=Depends(_network_admin)):
    return _claim_debit(merchant_id, application_id, environment, data, db, user)


@router.post(PROFILE_PATH+"/token-debit-test")
def token_debit_test(merchant_id: str, application_id: str, environment: profiles.Environment,
                     data: TokenDebitRequest, db: Session=Depends(get_db), user: User=Depends(_network_admin)):
    return _claim_debit(merchant_id, application_id, environment, data, db, user)


def _claim_debit(merchant_id, application_id, environment, data, db, user):
    from uuid import uuid4
    import hashlib
    from providers.iveri import sandbox_debit_test as adapter
    _sandbox_token_application(db,merchant_id,application_id,environment)
    if settings.IVERI_SANDBOX_DEBIT_TEST_ENABLED is not True:
        raise HTTPException(409,"Sandbox debit certification disabled")
    try:
        # Merchant and application locks serialize the durable claim. Even a
        # different profile/application cannot bypass an existing merchant test.
        row=profiles.scope(db,merchant_id,application_id,environment)
        if row is None or row.state!="staged" or row.version!=data.expected_version:
            raise ValueError("Current sandbox profile required")
        profile=profiles._decode(row,merchant_id)
        if (profile.authentication!="legacy" or profile.currency!="LSL"
                or "collections" not in profile.products or profile.max_amount_minor is None
                or profile.max_amount_minor<adapter.TEST_AMOUNT_MINOR):
            raise ValueError("Approved legacy LSL collection profile required")
        previous=db.scalar(select(AuditLog.id).where(AuditLog.merchant_id==merchant_id,
            AuditLog.action==SANDBOX_DEBIT_ACTION).limit(1))
        if previous is not None:
            raise ValueError("Existing certification attempt requires reconciliation")
        cfg=IVeriTestConfig(str(profile.certificate_id),str(profile.provider_application_id))
        reference="cert-debit-"+uuid4().hex
        trace="cert-trace-"+uuid4().hex
        today=_mandate_today()
        tokenized = isinstance(data, TokenDebitRequest)
        if tokenized:
            from services.iveri_sandbox_tokens import certification_fixture
            if (settings.IVERI_SANDBOX_TOKEN_DEBIT_ENABLED is not True
                    or settings.IVERI_SANDBOX_TOKENIZATION_ENABLED is not True):
                raise ValueError("Token debit testing disabled")
            token = certification_fixture(db, merchant_id=merchant_id, application_id=application_id,
                token_id=data.token_id, token_version=data.token_version, expected_version=row.version,
                expected_revision=credential_revision(row.ciphertext), today=today)
            body = adapter.prepare_token_debit(cfg, token, today=today, reference=reference, trace=trace)
        else:
            body=adapter.prepare(cfg,expiry=data.expiry,today=today,reference=reference,trace=trace)
        audit=write_audit(db,actor_type="user",actor_id=str(user.id),action=SANDBOX_DEBIT_ACTION,
            resource_type="iveri_environment_profile",resource_id=application_id,merchant_id=merchant_id,
            metadata={"environment":"sandbox","profile_version":row.version,
                "credential_revision":credential_revision(row.ciphertext),"reference":reference,
                "trace":trace,"packet_sha256":hashlib.sha256(body).hexdigest(),
                "instrument":"token" if tokenized else "direct",
                "amount_minor":adapter.TEST_AMOUNT_MINOR,"currency":"LSL","outcome":"started",
                "payment_verified":False,"posting_enabled":False,"live_enabled":False})
        audit_id=audit.id
        db.commit()
    except (ValueError,LookupError):
        db.rollback()
        raise HTTPException(409,"Current approved test profile and unused certification attempt required") from None
    # One external invocation after commit. Any crash or failed write leaves a
    # permanently blocked started record. No replay or automatic retry route.
    outcome="response_review_required"
    status=code=request_sha256=None
    gateway_evidence=None
    try:
        if tokenized:
            result = adapter.execute_token_debit(cfg, token, today=today, reference=reference,
                                                 trace=trace, confirmed=data.confirm_non_3ds_cit)
        else:
            result=adapter.execute_confirmed_test(cfg,expiry=data.expiry,today=today,
                reference=reference,trace=trace,**data.model_dump(exclude={"expected_version","expiry"}))
        if type(result) is adapter.TestDebitEvidence:
            gateway_evidence=result.gateway_evidence
            if type(result.http_status) is int and 200<=result.http_status<=599:
                status=result.http_status
            if isinstance(result.provider_code,str) and result.provider_code.isascii() and result.provider_code.isdecimal() and 1<=len(result.provider_code)<=3:
                code=result.provider_code
            if result.outcome in ("http_review_required","response_review_required","transport_unavailable","review_required"):
                outcome=result.outcome
            elif result.outcome=="reported_test_approval" and status==200 and code=="0":
                outcome=result.outcome
                if isinstance(result.request_sha256,str) and len(result.request_sha256)==64 and all(c in "0123456789abcdef" for c in result.request_sha256):
                    request_sha256=result.request_sha256
    except Exception:
        outcome="transport_unavailable"
    audit=db.get(AuditLog,audit_id,populate_existing=True,with_for_update=True)
    if audit is None or audit.metadata_json.get("outcome")!="started":
        db.rollback()
        raise HTTPException(409,"Certification attempt requires manual reconciliation")
    audit.metadata_json={**audit.metadata_json,"outcome":outcome,"http_status":status,
        "provider_code":code,"gateway_evidence":gateway_evidence,"request_sha256":request_sha256,"observed_at":datetime.now(timezone.utc).isoformat()}
    payload=_debit_test_summary(audit)
    db.commit()
    return payload


@router.get(SANDBOX_DEBIT_PATH)
def read_sandbox_debit_certification(merchant_id: str,application_id: str,environment: profiles.Environment,
                                     db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    _sandbox_token_application(db,merchant_id,application_id,environment)
    audit=db.scalar(select(AuditLog).where(AuditLog.merchant_id==merchant_id,
        AuditLog.resource_id==application_id,AuditLog.action==SANDBOX_DEBIT_ACTION)
        .order_by(AuditLog.created_at.desc()).limit(1))
    return {"environment":"sandbox","enabled":settings.IVERI_SANDBOX_DEBIT_TEST_ENABLED is True,
        "attempt":_debit_test_summary(audit) if audit is not None else None,
        "retry_authorized":False,"posting_enabled":False,"live_enabled":False}


class SandboxCertificationStatusRequest(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    expected_version: int=Field(gt=0,le=2147483647)
    debit_audit_id: str=Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
    confirm_test_application: Literal[True]
    confirm_legacy_authentication: Literal[True]
    confirm_readonly_only: Literal[True]


SANDBOX_CERTIFICATION_STATUS_ACTION="iveri.sandbox_debit_certification.status"
SANDBOX_CERTIFICATION_STATUS_PATH=SANDBOX_DEBIT_PATH+"/status"


def _certification_status_summary(row):
    m=row.metadata_json
    return {"schema_version":1,"source":"certification_status_enquiry","environment":"sandbox",
        "audit_id":row.id,"debit_audit_id":m["debit_audit_id"],"profile_version":m["profile_version"],
        "reference":m["reference"],"trace":m["trace"],"amount_minor":100,"currency":"LSL",
        "outcome":m["outcome"],"http_status":m.get("http_status"),"provider_code":m.get("provider_code"),
        "observed_at":m.get("observed_at"),"comparison":m.get("comparison","review_required"),"gateway_evidence":m.get("gateway_evidence"),
        "payment_verified":False,"provider_certified":False,"retry_authorized":False,
        "execution_authorized":False,"posting_enabled":False,"live_enabled":False}


@router.post(SANDBOX_CERTIFICATION_STATUS_PATH)
def observe_sandbox_certification_status(merchant_id: str,application_id: str,environment: profiles.Environment,
                                          data: SandboxCertificationStatusRequest,db: Session=Depends(get_db),
                                          user: User=Depends(_network_admin)):
    from providers.iveri import certification_status as adapter
    import hashlib
    _sandbox_token_application(db,merchant_id,application_id,environment)
    if settings.IVERI_SANDBOX_READONLY_ENABLED is not True:
        raise HTTPException(409,"Sandbox read-only enquiry disabled")
    try:
        row=profiles.scope(db,merchant_id,application_id,environment)
        if row is None or row.state!="staged" or row.version!=data.expected_version:
            raise ValueError("Current sandbox profile required")
        profile=profiles._decode(row,merchant_id)
        if profile.authentication!="legacy" or profile.currency!="LSL":
            raise ValueError("Original approved legacy LSL profile required")
        original=db.scalar(select(AuditLog).where(AuditLog.id==str(data.debit_audit_id),
            AuditLog.merchant_id==merchant_id,AuditLog.resource_id==application_id,
            AuditLog.action==SANDBOX_DEBIT_ACTION).with_for_update())
        if original is None:
            raise ValueError("Original certification attempt unavailable")
        m=original.metadata_json or {}
        if (m.get("environment")!="sandbox" or m.get("profile_version")!=row.version
                or m.get("credential_revision")!=credential_revision(row.ciphertext)
                or m.get("amount_minor")!=100 or m.get("currency")!="LSL"
                or m.get("outcome") not in ("started","reported_test_approval","review_required",
                    "http_review_required","response_review_required","transport_unavailable")):
            raise ValueError("Original profile or attempt mismatch")
        # A started Debit may still be in flight; permit status only after a
        # conservative interval. Never alter the original Debit observation.
        now=datetime.now(timezone.utc)
        created=original.created_at
        if created.tzinfo is None:
            created=created.replace(tzinfo=timezone.utc)
        if now-created<timedelta(seconds=60):
            raise ValueError("Certification attempt too recent")
        previous=db.scalars(select(AuditLog).where(AuditLog.merchant_id==merchant_id,
            AuditLog.resource_id==application_id,AuditLog.action==SANDBOX_CERTIFICATION_STATUS_ACTION)
            .order_by(AuditLog.created_at.desc()).limit(3)).all()
        if len(previous)>=3:
            raise ValueError("Manual reconciliation required")
        if previous:
            last=previous[0]
            stamp=last.created_at
            if stamp.tzinfo is None:
                stamp=stamp.replace(tzinfo=timezone.utc)
            if now-stamp<timedelta(seconds=60) or last.metadata_json.get("outcome")=="started":
                raise ValueError("Previous status observation requires review")
        cfg=IVeriTestConfig(str(profile.certificate_id),str(profile.provider_application_id))
        terms={"reference":m["reference"],"trace":m["trace"],"expected_request_sha256":m.get("request_sha256")}
        body=adapter.prepare(cfg,**terms)
        original_outcome=m["outcome"]
        original_code=m.get("provider_code")
        audit=write_audit(db,actor_type="user",actor_id=str(user.id),action=SANDBOX_CERTIFICATION_STATUS_ACTION,
            resource_type="iveri_environment_profile",resource_id=application_id,merchant_id=merchant_id,
            metadata={"environment":"sandbox","profile_version":row.version,
                "debit_audit_id":original.id,"reference":terms["reference"],"trace":terms["trace"],
                "packet_sha256":hashlib.sha256(body).hexdigest(),"outcome":"started",
                "original_outcome":original_outcome,"original_code":original_code})
        audit_id=audit.id
        db.commit()
    except (ValueError,LookupError,KeyError):
        db.rollback()
        raise HTTPException(409,"Current original certification attempt and permitted read-only observation required") from None
    outcome="response_review_required"
    status=code=None
    gateway_evidence=None
    try:
        result=adapter.observe_confirmed_test(cfg,**terms,
            confirm_test_application=data.confirm_test_application,
            confirm_legacy_authentication=data.confirm_legacy_authentication,
            confirm_readonly_only=data.confirm_readonly_only)
        if type(result) is adapter.CertificationStatusEvidence:
            gateway_evidence=result.gateway_evidence
            if type(result.http_status) is int and 200<=result.http_status<=599:
                status=result.http_status
            if isinstance(result.provider_code,str) and result.provider_code.isascii() and result.provider_code.isdecimal() and 1<=len(result.provider_code)<=3:
                code=result.provider_code
            if result.outcome in ("http_review_required","response_review_required","transport_unavailable","correlation_mismatch"):
                outcome=result.outcome
            elif status==200 and code is not None and (result.outcome=="review_required" or
                    (result.outcome=="reported_test_approval" and code=="0")):
                outcome=result.outcome
    except Exception:
        outcome="transport_unavailable"
    comparison="review_required"
    if outcome in ("reported_test_approval","review_required"):
        if original_outcome in ("reported_test_approval","review_required"):
            comparison="consistent_reported_outcome" if outcome==original_outcome and code==original_code else "conflicting_reported_outcome"
        else:
            comparison="previous_outcome_uncertain"
    audit=db.get(AuditLog,audit_id,populate_existing=True,with_for_update=True)
    if audit is None or audit.metadata_json.get("outcome")!="started":
        db.rollback()
        raise HTTPException(409,"Status observation requires manual reconciliation")
    audit.metadata_json={**audit.metadata_json,"outcome":outcome,"http_status":status,
        "provider_code":code,"gateway_evidence":gateway_evidence,"comparison":comparison,"observed_at":datetime.now(timezone.utc).isoformat()}
    payload=_certification_status_summary(audit)
    db.commit()
    return payload


@router.get(SANDBOX_CERTIFICATION_STATUS_PATH)
def read_sandbox_certification_status(merchant_id: str,application_id: str,environment: profiles.Environment,
                                       db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    _sandbox_token_application(db,merchant_id,application_id,environment)
    rows=db.scalars(select(AuditLog).where(AuditLog.merchant_id==merchant_id,
        AuditLog.resource_id==application_id,AuditLog.action==SANDBOX_CERTIFICATION_STATUS_ACTION)
        .order_by(AuditLog.created_at.desc()).limit(3)).all()
    return {"environment":"sandbox","enabled":settings.IVERI_SANDBOX_READONLY_ENABLED is True,
        "observations":[_certification_status_summary(r) for r in rows],
        "retry_authorized":False,"posting_enabled":False,"live_enabled":False}


@router.get(PROFILE_PATH+"/accounting-rehearsal")
def sandbox_accounting_rehearsal(merchant_id: str,application_id: str,environment: profiles.Environment,
                                 db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    """Fixed synthetic lifecycle report, independent of real transaction evidence."""
    from providers.iveri.accounting_lifecycle import fixed_lifecycle
    _sandbox_token_application(db,merchant_id,application_id,environment)
    report=fixed_lifecycle()
    db.rollback()
    return report


@router.get(PROFILE_PATH+"/certification-readiness")
def certification_readiness_inventory(merchant_id: str,application_id: str,environment: profiles.Environment,
                                      db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    """Read-only current-profile inventory. Never turns reported evidence into certification."""
    from providers.iveri.certification_readiness import inventory
    if environment!="sandbox":
        raise HTTPException(409,"Certification evidence inventory is sandbox only")
    try:
        return inventory(db,merchant_id=merchant_id,application_id=application_id)
    except LookupError:
        raise HTTPException(404,"Application unavailable") from None
    except ValueError:
        raise HTTPException(409,"Certification inventory unavailable") from None
    finally:
        db.rollback()


@router.get(PROFILE_PATH+"/report-rehearsal")
def sandbox_report_rehearsal(merchant_id: str, application_id: str, environment: profiles.Environment,
                             db: Session=Depends(get_db), user: User=Depends(_network_admin)):
    """Fixed offline archive checks. No file upload, bank request or ledger evidence."""
    from providers.iveri.report_import import fixed_report_rehearsal
    if environment != "sandbox":
        raise HTTPException(409, "Report rehearsal is sandbox only")
    try:
        profiles.scope(db, merchant_id, application_id, environment)
        return fixed_report_rehearsal()
    except LookupError:
        raise HTTPException(404, "Application unavailable") from None
    except ValueError:
        raise HTTPException(409, "Report rehearsal unavailable") from None
    finally:
        db.rollback()


class ReconRequestRehearsal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=1, le=2147483646, strict=True)
    acquirer_cycle: str = Field(pattern=r"^[0-9]{5,8}$")


@router.post(PROFILE_PATH+"/report-request-rehearsal")
def sandbox_report_request_rehearsal(merchant_id: str, application_id: str, environment: profiles.Environment,
                                      data: ReconRequestRehearsal, db: Session=Depends(get_db),
                                      user: User=Depends(_network_admin)):
    """Prepare and discard an encrypted profile's reporting request locally."""
    from providers.iveri.report_request import prepare_recon_request
    if environment != "sandbox":
        raise HTTPException(409, "Report request rehearsal is sandbox only")
    try:
        row = profiles.scope(db, merchant_id, application_id, environment)
        if row is None or row.state != "staged" or row.version != data.expected_version:
            raise ValueError("Current staged profile required")
        profile = profiles._decode(row, merchant_id)
        reporting = profile.reporting
        if reporting is None:
            raise ValueError("Reporting settings required")
        prepare_recon_request(certificate_id=profile.certificate_id, user_group=reporting.user_group,
            username=reporting.username.get_secret_value(), password=reporting.password.get_secret_value(),
            acquirer=reporting.acquirer, merchant_usn=reporting.merchant_usn, cycle=data.acquirer_cycle)
        return {"schema_version":1,"environment":"sandbox","profile_version":row.version,
                "source":"local_request_preparation","command":"RECON","mode":"Test","format":"XML",
                "request_prepared":True,"bank_authenticated":False,"network_requested":False,
                "settlement_verified":False,"persisted":False,"posting_enabled":False,"live_enabled":False}
    except LookupError:
        raise HTTPException(404, "Application unavailable") from None
    except ValueError:
        raise HTTPException(409, "Current valid reporting profile required") from None
    finally:
        db.rollback()


class Start3DS(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_version: int = Field(gt=0)
    mpi: Literal["bankserv", "cybersource"]
    scenario: Literal["frictionless", "challenge", "failure"]
    confirm_test_application: Literal[True]
    confirm_test_instrument: Literal[True]
    confirm_mpi: Literal[True]


@router.post(PROFILE_PATH+"/3ds-enrollment")
def start_3ds(merchant_id: str, application_id: str, environment: profiles.Environment,
              data: Start3DS, db: Session=Depends(get_db), user: User=Depends(_network_admin)):
    from providers.iveri.sandbox_enrollment import start
    from providers.iveri.callback_verification import trust
    if (environment != "sandbox" or settings.IVERI_SANDBOX_3DS_ENABLED is not True
            or settings.IVERI_SANDBOX_3DS_MPI != data.mpi):
        raise HTTPException(409, "3DS sandbox or selected MPI unavailable")
    try:
        trust(settings)
        row = profiles.scope(db, merchant_id, application_id, environment)
        if row is None or row.version != data.expected_version or row.state != "staged":
            raise ValueError()
        profile = profiles._decode(row, merchant_id)
        if (profile.currency != "LSL" or "collections" not in profile.products
                or (profile.max_amount_minor or 0) < 100):
            raise ValueError()
        cfg = IVeriTestConfig(str(profile.certificate_id), str(profile.provider_application_id))
        now = datetime.now(timezone.utc)
        recent = db.scalar(select(AuditLog.id).where(AuditLog.merchant_id == merchant_id,
            AuditLog.action == "iveri.sandbox.3ds", AuditLog.created_at >= now-timedelta(seconds=60)).limit(1))
        if recent:
            raise ValueError()
        audit = write_audit(db, actor_type="user", actor_id=str(user.id), action="iveri.sandbox.3ds",
            merchant_id=merchant_id, resource_type="iveri_environment_profile", resource_id=application_id,
            metadata=dict(outcome="issued", scenario=data.scenario, mpi=data.mpi, version=row.version,
                          revision=credential_revision(row.ciphertext), environment="sandbox",
                          authentication_verified=False, debit_authorized=False))
        form = start(cfg, mpi=data.mpi, scenario=data.scenario, audit_id=audit.id, today=_mandate_today())
        db.commit()
        return {"endpoint": form.endpoint, "fields": form.fields, "debit_authorized": False}
    except (ValueError, LookupError):
        db.rollback()
        raise HTTPException(409, "Check callback trust, the test profile, pinned ID and 60-second cooldown") from None
