"""Company-scoped test integration diagnostics; no secrets or external probes."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from core.access_control import get_current_active_user
from core.developer_scopes import LENDING_MPESA_REQUEST_SCOPE, LENDING_MPESA_SCOPE
from database.models import ApiKey, Event, TenantUserMembership, User, WebhookDelivery, WebhookEndpoint
from database.session import get_db
from database.models import PaymentCustomer
from database.models.collection import LenderRepaymentSnapshot as Snapshot
from routers.lending_mpesa import _today
from services.lending_mpesa_preflight import (CheckoutPreflight, DisbursementPreflight,
    checkout_preflight, disbursement_preflight)
from routers.tenant_credentials import _authorized_application
from services.audit import write_audit
from services.lending_company import active_credential_management, find_binding, utc
from services.lending_delivery import approved
from services.lending_request_events import TYPES

router = APIRouter(prefix="/tenant-portal/merchants/{merchant_id}/applications/{application_id}/integration",
                   tags=["Lending integration dashboard"])


def _scope(db, user, merchant_id, application_id):
    app = _authorized_application(db, user, merchant_id, application_id)
    binding = find_binding(db, application_id)
    if not binding or binding.merchant_id != merchant_id or app.environment != "test" or binding.environment != "test":
        raise HTTPException(404, "Test integration not found")
    return app, binding


def dedicated(endpoint):
    return isinstance(endpoint.event_types, list) and sorted(endpoint.event_types, key=str) == sorted(TYPES)


@router.get("")
def dashboard(merchant_id: str, application_id: str, response: Response,
              db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    app, binding = _scope(db, user, merchant_id, application_id)
    response.headers["Cache-Control"] = "private, no-store"
    now = datetime.now(timezone.utc)
    keys = db.scalars(select(ApiKey).where(ApiKey.application_id == application_id,
        ApiKey.revoked_at.is_(None), ApiKey.expires_at > now)).all()
    scopes = {scope: sum(k.scopes == [scope] and k.prefix.startswith("ipb_test_") for k in keys)
              for scope in ("payments:capabilities:read", LENDING_MPESA_SCOPE, LENDING_MPESA_REQUEST_SCOPE)}
    target = approved(db, application_id, merchant_id)
    endpoints = db.scalars(select(WebhookEndpoint).where(WebhookEndpoint.application_id == application_id,
        WebhookEndpoint.merchant_id == merchant_id).order_by(WebhookEndpoint.created_at.desc())).all()
    subscriptions = [{"id": e.id, "state": "disabled" if not e.enabled else
                      "approved" if target and target[0].id == e.id else "unapproved"}
                     for e in endpoints if dedicated(e)]
    owned = select(WebhookEndpoint.id).where(WebhookEndpoint.application_id == application_id,
                                             WebhookEndpoint.merchant_id == merchant_id)
    rows = db.execute(select(Event, WebhookDelivery).outerjoin(WebhookDelivery, and_(
        WebhookDelivery.event_id == Event.id, WebhookDelivery.webhook_endpoint_id.in_(owned)))
        .where(Event.application_id == application_id, Event.merchant_id == merchant_id,
               Event.event_type.in_(TYPES)).order_by(Event.created_at.desc(), Event.id.desc()).limit(50))
    history = [{"id": event.public_id, "type": event.event_type.split(".")[-1],
                "created_at": utc(event.created_at), "status": delivery.status if delivery else "not_queued",
                "attempts": delivery.attempt_count if delivery else 0,
                "http_status": delivery.last_status_code if delivery else None,
                "next_attempt": utc(delivery.next_attempt_at) if delivery else None}
               for event, delivery in rows]
    return {"application_id": app.id, "merchant_id": merchant_id, "platform": binding.platform,
            "company_id": binding.external_company_id, "binding_status": binding.status,
            "reviewed": active_credential_management(db, app), "keys": scopes,
            "subscriptions": subscriptions, "delivery_enabled": bool(target),
            "history": history, "checked_at": now, "execution_authorized": False}


@router.post("/subscriptions/{endpoint_id}/disable")
def disable(merchant_id: str, application_id: str, endpoint_id: str,
            db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    _scope(db, user, merchant_id, application_id)
    if not db.scalar(select(TenantUserMembership.id).where(TenantUserMembership.user_id == user.id,
            TenantUserMembership.merchant_id == merchant_id, TenantUserMembership.status == "active",
            TenantUserMembership.role == "owner")):
        raise HTTPException(403, "Business owner required")
    endpoint = db.scalar(select(WebhookEndpoint).where(WebhookEndpoint.id == endpoint_id,
        WebhookEndpoint.application_id == application_id, WebhookEndpoint.merchant_id == merchant_id).with_for_update())
    if not endpoint or not dedicated(endpoint):
        raise HTTPException(404, "Subscription not found")
    if endpoint.enabled:
        endpoint.enabled = False
        write_audit(db, actor_type="user", actor_id=user.id, action="lending.webhook_disabled",
                    resource_type="webhook_endpoint", resource_id=endpoint.id, merchant_id=merchant_id,
                    metadata={"application_id": application_id})
        db.commit()
    return {"enabled": False}


def _reviewed(db, user, merchant_id, application_id):
    app, binding = _scope(db, user, merchant_id, application_id)
    if not active_credential_management(db, app):
        raise HTTPException(403, "Reviewed test access required")
    return binding


@router.get("/playground")
def fixtures(merchant_id: str, application_id: str, response: Response,
             db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    _reviewed(db, user, merchant_id, application_id)
    response.headers["Cache-Control"] = "private, no-store"
    today = _today()
    customers = select(PaymentCustomer.id).where(PaymentCustomer.application_id == application_id,
                                                  PaymentCustomer.state == "active")
    latest = select(Snapshot.loan_reference, func.max(Snapshot.version).label("version")).where(
        Snapshot.application_id == application_id).group_by(Snapshot.loan_reference).subquery()
    loans = db.scalars(select(Snapshot).join(latest, and_(
        Snapshot.loan_reference == latest.c.loan_reference, Snapshot.version == latest.c.version))
        .where(Snapshot.application_id == application_id, Snapshot.customer_id.in_(customers),
               Snapshot.as_of == today).order_by(Snapshot.loan_reference).limit(50))
    return {"merchant_id": merchant_id, "application_id": application_id, "as_of": today,
            "customers": list(db.scalars(customers.order_by(PaymentCustomer.id).limit(50))),
            "loans": [{"customer_id": r.customer_id, "loan_reference": r.loan_reference,
                       "expected_snapshot_version": r.version, "expected_snapshot_fingerprint": r.fingerprint,
                       "outstanding_minor": r.outstanding_minor,
                       "installment_remaining_minor": r.installment_remaining_minor} for r in loans]}


@router.post("/playground")
def preview(merchant_id: str, application_id: str, data: DisbursementPreflight | CheckoutPreflight,
            response: Response, db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    binding = _reviewed(db, user, merchant_id, application_id)
    response.headers["Cache-Control"] = "private, no-store"
    check = disbursement_preflight if isinstance(data, DisbursementPreflight) else checkout_preflight
    try:
        return check(db, merchant_id=merchant_id, application_id=application_id,
                     binding=binding, data=data, today=_today())
    except ValueError:
        raise HTTPException(409, "Customer or loan snapshot unavailable. Refresh the test fixtures.") from None
