"""Platform-reviewed company onboarding for synthetic lending integrations only."""
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.developer_scopes import safe_test_scopes
from database.models import ApiKey, Application, LendingCompanyBinding, Merchant, User
from database.session import get_db
from routers.merchant_network_admin import _network_admin
from services.audit import write_audit
from services.lending_company import (
    binding_active, binding_matches, binding_payload, contract_eligible,
    find_binding, get_contract, utc,
)

router = APIRouter(prefix="/admin/lending", tags=["Lending company onboarding"])
PATH = "/merchants/{merchant_id}/applications/{application_id}"


class BindingCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    platform: str = Field(pattern=r"^[a-z][a-z0-9_-]{2,39}$")
    external_company_id: UUID
    confirm_test_only: Literal[True]


class ActivateTestApplication(BaseModel):
    model_config = ConfigDict(extra="forbid")
    binding_id: UUID
    confirm_test_only: Literal[True]


def _app(db, merchant_id, application_id, *, lock=False):
    query = select(Application).where(
        Application.id == str(application_id), Application.merchant_id == str(merchant_id))
    app = db.scalar(query.with_for_update() if lock else query)
    if app is None:
        raise HTTPException(404, "Application not found")
    return app


def _eligible(db, app, *, lock=False):
    merchant = db.get(Merchant, app.merchant_id)
    contract = get_contract(db, app.merchant_id, lock=lock)
    if (app.environment != "test" or not merchant or merchant.status != "active"
            or not contract_eligible(db, contract, app.merchant_id)):
        raise HTTPException(409, "Active approved own-shortcode test merchant required")
    return contract


def _summary(db, app, binding):
    contract = get_contract(db, app.merchant_id)
    return {
        "merchant_id": app.merchant_id, "application_id": app.id,
        "application_status": app.status, "environment": app.environment,
        "binding": binding_payload(binding) if binding else None,
        "test_api_enabled": binding_active(db, binding, app, contract),
        "execution_authorized": False, "live_enabled": False,
    }


@router.get(PATH + "/binding")
def view_binding(merchant_id: UUID, application_id: UUID, response: Response,
                 db: Session = Depends(get_db), _: User = Depends(_network_admin)):
    app = _app(db, merchant_id, application_id)
    response.headers["Cache-Control"] = "no-store"
    return _summary(db, app, find_binding(db, app.id))


@router.post(PATH + "/binding", status_code=201)
def register_binding(merchant_id: UUID, application_id: UUID, data: BindingCreate,
                     response: Response, db: Session = Depends(get_db),
                     user: User = Depends(_network_admin)):
    """Lock the external identity to one merchant and one test application."""
    app = _app(db, merchant_id, application_id, lock=True)
    contract = _eligible(db, app, lock=True)
    existing = find_binding(db, app.id, lock=True)
    response.headers["Cache-Control"] = "no-store"
    external = str(data.external_company_id)
    if data.external_company_id.int == 0:
        raise HTTPException(422, "Nonzero external company identifier required")
    if existing is not None:
        if (not binding_matches(existing, app, contract) or existing.platform != data.platform
                or existing.external_company_id != external):
            raise HTTPException(409, "Company binding is immutable")
        response.status_code = 200
        return _summary(db, app, existing)
    if app.status != "inactive":
        raise HTTPException(409, "Only inactive test applications can be bound")
    row = LendingCompanyBinding(
        platform=data.platform, external_company_id=external,
        merchant_id=app.merchant_id, application_id=app.id,
        contract_id=contract.id, environment="test", status="pending", created_by=user.id,
    )
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        # Generic conflict deliberately does not disclose another company's mapping.
        raise HTTPException(409, "Company, merchant or application is already bound") from None
    write_audit(db, actor_type="user", actor_id=user.id, action="lending_company.bound",
                resource_type="lending_company_binding", resource_id=row.id, merchant_id=app.merchant_id,
                metadata={"platform": row.platform, "external_company_id": external, "application_id": app.id})
    result = _summary(db, app, row)
    db.commit()
    return result


@router.post(PATH + "/activate-test")
def activate_test(merchant_id: UUID, application_id: UUID, data: ActivateTestApplication,
                  response: Response, db: Session = Depends(get_db),
                  user: User = Depends(_network_admin)):
    """Review existing staged test credentials before enabling local rehearse/read APIs."""
    app = _app(db, merchant_id, application_id, lock=True)
    contract = _eligible(db, app, lock=True)
    binding = find_binding(db, app.id, lock=True)
    if not binding_matches(binding, app, contract) or binding.id != str(data.binding_id):
        raise HTTPException(409, "Exact company binding required")
    response.headers["Cache-Control"] = "no-store"
    if binding_active(db, binding, app, contract):
        return _summary(db, app, binding)
    if app.status != "inactive" or binding.status not in {"pending", "disabled"}:
        raise HTTPException(409, "Application is not staged for test review")
    now = datetime.now(timezone.utc)
    keys = db.scalars(select(ApiKey).where(ApiKey.application_id == app.id,
        ApiKey.revoked_at.is_(None)).with_for_update()).all()
    eligible_keys = []
    for key in keys:
        if key.expires_at is not None and utc(key.expires_at) <= now:
            continue
        scopes = set(key.scopes or [])
        if (key.expires_at is None or not key.prefix.startswith("ipb_test_")
                or len(scopes) != len(key.scopes or []) or not safe_test_scopes(scopes)):
            raise HTTPException(409, "Revoke incompatible credentials before activation")
        eligible_keys.append(scopes)
    if {"payments:capabilities:read"} not in eligible_keys:
        raise HTTPException(409, "Stage an unexpired dedicated discovery key before review")
    binding.status = "active"
    binding.activated_by = user.id
    binding.activated_at = now
    app.status = "active"
    write_audit(db, actor_type="user", actor_id=user.id, action="lending_company.test_activated",
                resource_type="lending_company_binding", resource_id=binding.id, merchant_id=app.merchant_id,
                metadata={"application_id": app.id, "test_only": True, "execution_authorized": False})
    result = _summary(db, app, binding)
    db.commit()
    return result
