"""Tenant POS credential management, deliberately limited to inert test credentials.

New tenant applications remain inactive until a separately reviewed lending
test binding is activated. No route here activates an application or authorizes
live processing. Secrets are returned
once via authenticated POST and never logged or stored in plaintext.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.access_control import get_current_active_user
from core.developer_scopes import SAFE_TEST_SCOPES, safe_test_scopes
from core.security import generate_secret, sha256_text
from database.models import ApiKey, Application, TenantUserMembership, User
from database.session import get_db
from routers.tenant_portal import _allowed_tenant
from services.audit import write_audit
from services.lending_company import active_credential_management, utc

router = APIRouter(prefix="/tenant-portal", tags=["Tenant POS Credentials"])

# Compatibility alias for existing credential and contract tests.
_safe_scopes = safe_test_scopes


class TestCredentialCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    scopes: list[str] = Field(min_length=1, max_length=2)
    validity_days: int = Field(default=30, ge=1, le=90)


def _authorized_application(db: Session, user: User, merchant_id: str,
                            application_id: str) -> Application:
    _allowed_tenant(db, user, merchant_id)
    role = db.scalar(select(TenantUserMembership.role).where(
        TenantUserMembership.user_id == user.id,
        TenantUserMembership.merchant_id == merchant_id,
        TenantUserMembership.status == "active",
    ))
    if role not in {"owner", "developer"}:
        raise HTTPException(status_code=403, detail="Owner or developer role required")
    app = db.scalar(select(Application).where(
        Application.id == application_id,
        Application.merchant_id == merchant_id,
    ).with_for_update())
    if app is None:
        raise HTTPException(status_code=404, detail="Application not found")
    return app


def _key_info(row: ApiKey) -> dict:
    return {
        "id": row.id, "name": row.name, "prefix": row.prefix,
        "last4": row.last4, "scopes": row.scopes or [],
        "revoked": row.revoked_at is not None,
        "expires_at": utc(row.expires_at).isoformat() if row.expires_at else None,
        "created_at": utc(row.created_at).isoformat() if row.created_at else None,
        "last_used_at": utc(row.last_used_at).isoformat() if row.last_used_at else None,
    }


@router.get("/merchants/{merchant_id}/applications/{application_id}/credentials")
def list_credentials(merchant_id: str, application_id: str,
                     db: Session = Depends(get_db),
                     user: User = Depends(get_current_active_user)):
    _authorized_application(db, user, merchant_id, application_id)
    keys = db.scalars(select(ApiKey).where(
        ApiKey.application_id == application_id,
    ).order_by(ApiKey.created_at.desc())).all()
    return [_key_info(key) for key in keys]


@router.post("/merchants/{merchant_id}/applications/{application_id}/test-credentials",
             status_code=201)
def issue_inactive_test_credential(merchant_id: str, application_id: str,
                                   payload: TestCredentialCreate, response: Response,
                                   db: Session = Depends(get_db),
                                   user: User = Depends(get_current_active_user)):
    app = _authorized_application(db, user, merchant_id, application_id)
    usable = active_credential_management(db, app) if app.status == "active" else False
    if app.environment != "test" or (app.status != "inactive" and not usable):
        raise HTTPException(status_code=409, detail="Only staged or reviewed lending test applications are eligible")
    if not payload.name.strip():
        raise HTTPException(status_code=422, detail="Credential label required")
    scopes = set(payload.scopes)
    if len(scopes) != len(payload.scopes) or not _safe_scopes(scopes):
        raise HTTPException(status_code=422, detail="Only approved nonfinancial test scopes are permitted")
    secret = generate_secret("ipb_test_", 32)
    row = ApiKey(
        application_id=app.id, name=payload.name.strip(),
        prefix=secret[:16], last4=secret[-4:],
        secret_hash=sha256_text(secret), scopes=sorted(scopes),
        expires_at=datetime.now(timezone.utc) + timedelta(days=payload.validity_days),
    )
    db.add(row)
    db.flush()
    write_audit(
        db, actor_type="user", actor_id=user.id,
        action="tenant_api_key.test_issued", resource_type="api_key",
        resource_id=row.id, merchant_id=merchant_id,
        metadata={"scopes": sorted(scopes), "application_id": application_id},
    )
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return {**_key_info(row), "secret": secret, "usable": usable,
            "warning": ("Store securely now. Restricted local test API access only." if usable
                        else "Store securely now. This key is inert while the application is inactive.")}


@router.post("/merchants/{merchant_id}/applications/{application_id}/credentials/{key_id}/revoke")
def revoke_credential(merchant_id: str, application_id: str, key_id: str,
                      db: Session = Depends(get_db),
                      user: User = Depends(get_current_active_user)):
    _authorized_application(db, user, merchant_id, application_id)
    key = db.scalar(select(ApiKey).where(
        ApiKey.id == key_id, ApiKey.application_id == application_id,
    ).with_for_update())
    if key is None:
        raise HTTPException(status_code=404, detail="Credential not found")
    if key.revoked_at is not None:
        return {"id": key.id, "revoked": True}
    key.revoked_at = datetime.now(timezone.utc)
    write_audit(
        db, actor_type="user", actor_id=user.id,
        action="tenant_api_key.revoked", resource_type="api_key",
        resource_id=key.id, merchant_id=merchant_id,
        metadata={"application_id": application_id},
    )
    db.commit()
    return {"id": key.id, "revoked": True}


@router.post("/merchants/{merchant_id}/applications/{application_id}/credentials/{key_id}/rotate",
             status_code=201)
def rotate_inactive_test_credential(merchant_id: str, application_id: str,
                                    key_id: str, response: Response,
                                    db: Session = Depends(get_db),
                                    user: User = Depends(get_current_active_user)):
    """Replace a staged or reviewed test credential atomically."""
    app = _authorized_application(db, user, merchant_id, application_id)
    usable = active_credential_management(db, app) if app.status == "active" else False
    if app.environment != "test" or (app.status != "inactive" and not usable):
        raise HTTPException(status_code=409, detail="Only staged or reviewed lending test credentials can rotate")
    old = db.scalar(select(ApiKey).where(
        ApiKey.id == key_id, ApiKey.application_id == app.id,
    ).with_for_update())
    if old is None:
        raise HTTPException(status_code=404, detail="Credential not found")
    now = datetime.now(timezone.utc)
    if old.revoked_at is not None:
        raise HTTPException(status_code=409, detail="Credential was already revoked")
    if old.expires_at is not None:
        expiry = old.expires_at.replace(tzinfo=timezone.utc) if old.expires_at.tzinfo is None else old.expires_at
        if expiry <= now:
            raise HTTPException(status_code=409, detail="Credential has expired")
    scopes = set(old.scopes or [])
    if (not old.prefix.startswith("ipb_test_") or not scopes or "*" in scopes
            or not _safe_scopes(scopes) or len(old.scopes or []) != len(scopes)
            or (usable and old.expires_at is None)):
        raise HTTPException(status_code=409, detail="Credential scopes are not eligible for rotation")
    secret = generate_secret("ipb_test_", 32)
    replacement = ApiKey(
        application_id=app.id, name=old.name, prefix=secret[:16],
        secret_hash=sha256_text(secret), last4=secret[-4:],
        scopes=sorted(scopes), expires_at=now + timedelta(days=30),
    )
    db.add(replacement)
    db.flush()
    old.revoked_at = now
    write_audit(
        db, actor_type="user", actor_id=user.id,
        action="tenant_api_key.rotated", resource_type="api_key",
        resource_id=replacement.id, merchant_id=merchant_id,
        metadata={"application_id": application_id, "replaced_key_id": old.id},
    )
    db.commit()
    db.refresh(replacement)
    response.headers["Cache-Control"] = "no-store"
    return {**_key_info(replacement), "secret": secret, "usable": usable,
            "replaced_key_id": old.id,
            "warning": ("The previous key was revoked. Store this restricted test key securely." if usable
                        else "The previous key was revoked. Store this inactive test key securely.")}
