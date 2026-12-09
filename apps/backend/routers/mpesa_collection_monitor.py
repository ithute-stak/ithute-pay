"""Human collection monitor: cookie-authenticated, read-only, test scope only."""
from datetime import date, datetime
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.access_control import get_current_active_user
from database.models import TenantUserMembership, User
from database.session import get_db
from routers.merchant_network_admin import _network_admin, _company_application
from routers.tenant_portal import _financial_reporting_access
from services.collection_drafts import _scope
from services.mpesa_collection_schedule import discover_schedule
from services.mpesa_mandate_rehearsal import FixtureRegistration, register_fixture, list_fixtures, revoke_fixture
from services.lender_repayment_snapshots import latest_snapshot
from services.audit import write_audit
from services.mpesa_authorization_readiness import assess_company_readiness
from services.mpesa_certification import (
    EvidenceSubmission, EvidenceDecision, list_evidence, submit_evidence, review_evidence,
)

router = APIRouter(tags=["M-PESA collection monitor"])
TENANT_PATH = "/tenant-portal/merchants/{merchant_id}/applications/{application_id}/mpesa/collection-schedule"
ADMIN_PATH = "/admin/merchant-network/tenants/{merchant_id}/mpesa-profiles/{application_id}/collection-schedule"


def schedule_response(db, merchant_id, application_id, horizon_days, limit, after):
    if db.scalar(_scope(merchant_id, application_id)) is None:
        raise HTTPException(404, "Active test application not found")
    try:
        report = discover_schedule(db, merchant_id=merchant_id, application_id=application_id,
            today=datetime.now(ZoneInfo("Africa/Maseru")).date(),
            horizon_days=horizon_days, limit=limit, after=after)
    except ValueError:
        raise HTTPException(409, "Collection monitor unavailable: reviewed company sandbox configuration required") from None
    # The developer API returns fingerprints for exact preview requests.
    # Browser monitoring has no need to disclose them or any raw mandate fields.
    for row in report["items"]:
        row.pop("snapshot_fingerprint", None)
    return JSONResponse(report, headers={"Cache-Control": "no-store"})


@router.get(TENANT_PATH)
def tenant_schedule(merchant_id: UUID, application_id: UUID,
                    horizon_days: int = Query(7, ge=0, le=31),
                    limit: int = Query(50, ge=1, le=50), after: UUID | None = None,
                    db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    mid, aid = str(merchant_id), str(application_id)
    _financial_reporting_access(db, user, mid)
    return schedule_response(db, mid, aid, horizon_days, limit, after)


@router.get(ADMIN_PATH)
def admin_schedule(merchant_id: UUID, application_id: UUID,
                   horizon_days: int = Query(7, ge=0, le=31),
                   limit: int = Query(50, ge=1, le=50), after: UUID | None = None,
                   db: Session = Depends(get_db), _: User = Depends(_network_admin)):
    return schedule_response(db, str(merchant_id), str(application_id), horizon_days, limit, after)


# Human fixture management is deliberately separate from API-key payment routes.
FIXTURES_PATH = "/tenant-portal/merchants/{merchant_id}/applications/{application_id}/mpesa/mandate-fixtures"


class BrowserFixtureRegistration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    loan_reference: UUID
    expected_snapshot_version: int = Field(gt=0, le=2147483647, strict=True)
    maximum_minor: int = Field(gt=0, le=9999999999, strict=True)
    total_limit_minor: int = Field(gt=0, le=9999999999, strict=True)
    partial_amount_allowed: bool = Field(strict=True)
    frequency: Literal["once", "monthly"]
    starts_on: date
    expires_on: date
    day_from: int | None = Field(default=None, ge=1, le=31, strict=True)
    day_to: int | None = Field(default=None, ge=1, le=31, strict=True)
    confirm_synthetic_only: Literal[True]


def _fixture_access(db, user, merchant_id, application_id, *, write=False):
    _financial_reporting_access(db, user, merchant_id)
    if db.scalar(_scope(merchant_id, application_id)) is None:
        raise HTTPException(404, "Active test application not found")
    role = db.scalar(select(TenantUserMembership.role).where(
        TenantUserMembership.user_id == user.id,
        TenantUserMembership.merchant_id == merchant_id,
        TenantUserMembership.status == "active"))
    can_manage = role in ("owner", "manager")
    if write and not can_manage:
        raise HTTPException(403, "Owner or manager role required")
    return can_manage


def _fixture_snapshot(db, merchant_id, application_id, loan_reference):
    snapshot = latest_snapshot(db, merchant_id=merchant_id, application_id=application_id,
        loan_reference=str(loan_reference), today=datetime.now(ZoneInfo("Africa/Maseru")).date())
    if not snapshot or not snapshot["current_business_date"]:
        raise HTTPException(404, "Current synthetic lender snapshot unavailable")
    return snapshot


def _fixture_response(data):
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


@router.get(FIXTURES_PATH)
def tenant_fixtures(merchant_id: UUID, application_id: UUID,
                    limit: int = Query(50, ge=1, le=50), after: UUID | None = None,
                    db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    mid, aid = str(merchant_id), str(application_id)
    can_manage = _fixture_access(db, user, mid, aid)
    try:
        report = list_fixtures(db, merchant_id=mid, application_id=aid, limit=limit, after=after)
    except ValueError:
        raise HTTPException(409, "Test mandate list unavailable") from None
    return _fixture_response({**report, "source": "offline_mandate_workspace",
        "can_manage": can_manage, "dispatch_enabled": False, "execution_authorized": False})


@router.get(FIXTURES_PATH + "/snapshot/{loan_reference}")
def tenant_fixture_snapshot(merchant_id: UUID, application_id: UUID, loan_reference: UUID,
                            db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    mid, aid = str(merchant_id), str(application_id)
    _fixture_access(db, user, mid, aid, write=True)
    snapshot = _fixture_snapshot(db, mid, aid, loan_reference)
    return _fixture_response({key: snapshot[key] for key in (
        "loan_reference", "version", "as_of", "due_on", "outstanding_minor",
        "installment_remaining_minor", "currency", "source", "current_business_date",
        "debt_verified", "consent_verified", "execution_authorized", "dispatch_enabled")})


@router.post(FIXTURES_PATH)
def tenant_register_fixture(merchant_id: UUID, application_id: UUID, data: BrowserFixtureRegistration,
                            db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    mid, aid = str(merchant_id), str(application_id)
    _fixture_access(db, user, mid, aid, write=True)
    snapshot = _fixture_snapshot(db, mid, aid, data.loan_reference)
    if snapshot["version"] != data.expected_snapshot_version:
        raise HTTPException(409, "Snapshot changed; refresh before registration")
    try:
        terms = FixtureRegistration.model_validate({
            **data.model_dump(), "expected_snapshot_fingerprint": snapshot["fingerprint"]})
        result = register_fixture(db, merchant_id=mid, application_id=aid, data=terms,
            today=datetime.now(ZoneInfo("Africa/Maseru")).date())
        write_audit(db, actor_type="user", actor_id=user.id, merchant_id=mid,
            action="mpesa.fixture.registration_requested", resource_type="mandate",
            resource_id=result["mandate_id"], metadata={"application_id": aid, "synthetic_only": True})
        db.commit()
    except (ValueError, IntegrityError):
        db.rollback()
        raise HTTPException(409, "Test mandate registration unavailable or conflicting") from None
    return _fixture_response(result)


@router.post(FIXTURES_PATH + "/{mandate_id}/revoke")
def tenant_revoke_fixture(merchant_id: UUID, application_id: UUID, mandate_id: UUID,
                         db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    mid, aid = str(merchant_id), str(application_id)
    _fixture_access(db, user, mid, aid, write=True)
    try:
        result = revoke_fixture(db, merchant_id=mid, application_id=aid, mandate_id=mandate_id)
        if result is None:
            raise HTTPException(404, "Test mandate not found")
        write_audit(db, actor_type="user", actor_id=user.id, merchant_id=mid,
            action="mpesa.fixture.revocation_requested", resource_type="mandate",
            resource_id=result["mandate_id"], metadata={"application_id": aid, "synthetic_only": True})
        db.commit()
    except (ValueError, IntegrityError):
        db.rollback()
        raise HTTPException(409, "Test mandate cancellation unavailable") from None
    return _fixture_response(result)


# Independent read-only readiness assessment for both environments.
TENANT_READINESS_PATH = "/tenant-portal/merchants/{merchant_id}/applications/{application_id}/mpesa/authorization-readiness"
ADMIN_READINESS_PATH = "/admin/merchant-network/tenants/{merchant_id}/mpesa-profiles/{application_id}/authorization-readiness"


def _authorization_readiness(db, merchant_id, application_id):
    app, environment = _company_application(db, merchant_id, application_id)
    return JSONResponse(assess_company_readiness(db, app=app, environment=environment),
                        headers={"Cache-Control": "no-store"})


@router.get(TENANT_READINESS_PATH)
def tenant_authorization_readiness(merchant_id: UUID, application_id: UUID,
                                   db: Session = Depends(get_db),
                                   user: User = Depends(get_current_active_user)):
    mid, aid = str(merchant_id), str(application_id)
    _financial_reporting_access(db, user, mid)
    return _authorization_readiness(db, mid, aid)


@router.get(ADMIN_READINESS_PATH)
def admin_authorization_readiness(merchant_id: UUID, application_id: UUID,
                                  db: Session = Depends(get_db), _: User = Depends(_network_admin)):
    return _authorization_readiness(db, str(merchant_id), str(application_id))


# Metadata-only certification workspace. No provider calls or financial actions.

TENANT_EVIDENCE_PATH = TENANT_READINESS_PATH.replace("authorization-readiness", "certification-evidence")
ADMIN_EVIDENCE_PATH = ADMIN_READINESS_PATH.replace("authorization-readiness", "certification-evidence")


def _tenant_evidence_scope(db, user, mid, aid, *, write=False):
    _financial_reporting_access(db, user, mid)
    app, environment = _company_application(db, mid, aid, lock=write)
    role = db.scalar(select(TenantUserMembership.role).where(
        TenantUserMembership.user_id == user.id,
        TenantUserMembership.merchant_id == mid,
        TenantUserMembership.status == "active"))
    can_submit = role in ("owner", "manager")
    if write and not can_submit:
        raise HTTPException(403, "Owner or manager role required")
    return app, environment, can_submit


@router.get(TENANT_EVIDENCE_PATH)
def tenant_certification_evidence(merchant_id: UUID, application_id: UUID,
        limit: int = Query(25, ge=1, le=50), after: UUID | None = None,
        db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    app, environment, can_submit = _tenant_evidence_scope(db, user, str(merchant_id), str(application_id))
    result = list_evidence(db, app=app, environment=environment, limit=limit, after=after)
    return _fixture_response({**result, "can_submit": can_submit, "can_review": False})


@router.post(TENANT_EVIDENCE_PATH)
def tenant_submit_certification_evidence(merchant_id: UUID, application_id: UUID, data: EvidenceSubmission,
        db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    mid, aid = str(merchant_id), str(application_id)
    app, environment, _ = _tenant_evidence_scope(db, user, mid, aid, write=True)
    try:
        result, created = submit_evidence(db, app=app, environment=environment, actor_id=user.id, data=data)
        if created:
            write_audit(db, actor_type="user", actor_id=user.id, merchant_id=mid,
                action="mpesa.certification.reference_submitted", resource_type="mpesa_certification",
                resource_id=result["id"], metadata={"application_id": aid, "environment": environment,
                    "product": data.product, "category": data.category})
        db.commit()
    except (ValueError, IntegrityError):
        db.rollback()
        raise HTTPException(409, "Reference conflicts or current profile is unavailable; refresh before submission") from None
    return _fixture_response(result)


@router.get(ADMIN_EVIDENCE_PATH)
def admin_certification_evidence(merchant_id: UUID, application_id: UUID,
        limit: int = Query(25, ge=1, le=50), after: UUID | None = None,
        db: Session = Depends(get_db), _: User = Depends(_network_admin)):
    app, environment = _company_application(db, str(merchant_id), str(application_id))
    result = list_evidence(db, app=app, environment=environment, limit=limit, after=after, show_actors=True)
    return _fixture_response({**result, "can_submit": False, "can_review": True})


@router.post(ADMIN_EVIDENCE_PATH + "/{evidence_id}/review")
def admin_review_certification_evidence(merchant_id: UUID, application_id: UUID, evidence_id: UUID,
        data: EvidenceDecision, db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    mid, aid = str(merchant_id), str(application_id)
    app, environment = _company_application(db, mid, aid, lock=True)
    try:
        result = review_evidence(db, app=app, environment=environment, actor_id=user.id,
            evidence_id=evidence_id, data=data)
        if result is None:
            raise HTTPException(404, "Certification reference not found")
        write_audit(db, actor_type="user", actor_id=user.id, merchant_id=mid,
            action="mpesa.certification.local_review_recorded", resource_type="mpesa_certification",
            resource_id=result["id"], metadata={"application_id": aid, "environment": environment,
                "decision": data.decision, "reason": data.reason, "revision": result["revision"]})
        db.commit()
    except (ValueError, IntegrityError):
        db.rollback()
        raise HTTPException(409, "Independent review unavailable or conflicting; refresh before review") from None
    return _fixture_response(result)
