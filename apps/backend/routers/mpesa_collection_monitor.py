"""Human collection monitor: cookie-authenticated, read-only, test scope only."""
from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from core.access_control import get_current_active_user
from database.models import User
from database.session import get_db
from routers.merchant_network_admin import _network_admin
from routers.tenant_portal import _financial_reporting_access
from services.collection_drafts import _scope
from services.mpesa_collection_schedule import discover_schedule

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
