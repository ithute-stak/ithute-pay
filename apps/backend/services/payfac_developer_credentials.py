"""Test-only PayFac developer credential lifecycle. No provider calls."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from core.security import generate_secret, sha256_text
from database.models import ApiKey, TenantMerchantContract
from services.audit import write_audit
from services import payfac_routing as routing

SCOPES = frozenset({"payments:disbursements:test", "payments:disbursements:submit:test"})


def _eligible(key):
    return (key.prefix.startswith("ipb_test_") and len(key.scopes or []) == 1
            and key.scopes[0] in SCOPES)


def _utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def summary(key):
    return {
        "id": key.id, "name": key.name, "prefix": key.prefix, "last4": key.last4,
        "scopes": key.scopes, "revoked": key.revoked_at is not None,
        "expires_at": _utc(key.expires_at).isoformat() if key.expires_at else None,
        "created_at": _utc(key.created_at).isoformat() if key.created_at else None,
        "last_used_at": _utc(key.last_used_at).isoformat() if key.last_used_at else None,
    }


def _envelope(app):
    return {"merchant_id": app.merchant_id, "application_id": app.id,
            "environment": "test", "source": "sandbox_rehearsal",
            "dispatch_enabled": False, "live_enabled": False}


def _eligible_to_issue(db, app, profile):
    master, _ = routing._master(db, profile.master_application_id, app)
    if (profile.state != "reviewed" or not profile.reviewed_by
            or profile.reviewed_by == profile.proposed_by
            or master.version != profile.master_profile_version
            or not profile.sub_id.startswith("TEST-")):
        raise routing.PayfacRouteError(409, "Current reviewed sandbox company required")
    contract = db.scalar(select(TenantMerchantContract).where(
        TenantMerchantContract.tenant_merchant_id == app.merchant_id))
    now = datetime.now(timezone.utc)
    if contract is not None and (
            contract.status != "approved" or contract.kyc_status != "verified"
            or contract.custody_mode != "own_shortcode"
            or (contract.effective_at is not None and _utc(contract.effective_at) > now)
            or (contract.expires_at is not None and _utc(contract.expires_at) <= now)):
        raise routing.PayfacRouteError(409, "Eligible tenant contract required")


def _key(db, app_id, key_id):
    key = db.scalar(select(ApiKey).where(ApiKey.id == key_id,
        ApiKey.application_id == app_id).with_for_update())
    if key is None or not _eligible(key):
        raise routing.PayfacRouteError(404, "Scoped PayFac credential unavailable")
    return key


def list_keys(db, *, merchant_id, application_id):
    app, _ = routing._owned(db, merchant_id, application_id)
    rows = db.scalars(select(ApiKey).where(ApiKey.application_id == app.id)
                      .order_by(ApiKey.created_at.desc(), ApiKey.id.desc())).all()
    return {**_envelope(app), "credentials": [summary(key) for key in rows if _eligible(key)]}


def _new(db, *, app, user_id, name, scope, days, old=None):
    if scope not in SCOPES or not 2 <= len(name) <= 120 or not 1 <= days <= 90:
        raise ValueError("Invalid scoped test credential")
    secret = generate_secret("ipb_test_", 32)
    now = datetime.now(timezone.utc)
    row = ApiKey(application_id=app.id, name=name, prefix=secret[:16],
        last4=secret[-4:], secret_hash=sha256_text(secret), scopes=[scope],
        expires_at=now + timedelta(days=days))
    db.add(row)
    db.flush()
    metadata = {"application_id": app.id, "scope": scope, "validity_days": days}
    if old is not None:
        old.revoked_at = now
        metadata["replaced_key_id"] = old.id
    write_audit(db, actor_type="user", actor_id=user_id,
        action="iveri.payfac.credential_rotated" if old is not None else "iveri.payfac.credential_issued",
        resource_type="api_key", resource_id=row.id, merchant_id=app.merchant_id, metadata=metadata)
    return {**_envelope(app), "credential": summary(row), "secret": secret,
            "replaced_key_id": old.id if old is not None else None}


def issue(db, *, merchant_id, application_id, user_id, name, scope, days):
    app, profile = routing._owned(db, merchant_id, application_id)
    _eligible_to_issue(db, app, profile)
    return _new(db, app=app, user_id=user_id, name=name.strip(), scope=scope, days=days)


def rotate(db, *, merchant_id, application_id, user_id, key_id):
    app, profile = routing._owned(db, merchant_id, application_id)
    _eligible_to_issue(db, app, profile)
    old = _key(db, app.id, key_id)
    if old.revoked_at is not None or (old.expires_at is not None
            and _utc(old.expires_at) <= datetime.now(timezone.utc)):
        raise routing.PayfacRouteError(409, "Credential revoked or expired")
    return _new(db, app=app, user_id=user_id, name=old.name, scope=old.scopes[0], days=30, old=old)


def revoke(db, *, merchant_id, application_id, user_id, key_id):
    # Revocation remains available on a suspended or stale company profile.
    app, _ = routing._owned(db, merchant_id, application_id)
    key = _key(db, app.id, key_id)
    if key.revoked_at is None:
        key.revoked_at = datetime.now(timezone.utc)
        write_audit(db, actor_type="user", actor_id=user_id,
            action="iveri.payfac.credential_revoked", resource_type="api_key",
            resource_id=key.id, merchant_id=app.merchant_id,
            metadata={"application_id": app.id, "scope": key.scopes[0]})
    return {**_envelope(app), "credential": summary(key)}
