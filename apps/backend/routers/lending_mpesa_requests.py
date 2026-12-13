"""Company-owned durable lending requests, test-only and non-executing."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from core.access_control import MerchantContext, idempotency_key, merchant_context
from core.developer_scopes import LENDING_MPESA_REQUEST_SCOPE
from database.models import LendingMpesaRequest
from database.session import get_db
from routers.collections import CollectionRoute
from routers.lending_mpesa import _today
from services import lending_request_events as events
from services.lending_company import binding_active, find_binding, get_contract
from services.lending_mpesa_preflight import CheckoutPreflight, DisbursementPreflight, REFERENCE
from services.lending_mpesa_requests import create_request, cancel_request, owned_query, reconcile_request, request_payload

router = APIRouter(prefix="/payments/lending/mpesa/requests", tags=["Lending M-PESA test requests"],
                   route_class=CollectionRoute)


def request_context(ctx: MerchantContext = Depends(merchant_context), db: Session = Depends(get_db)):
    binding = find_binding(db, ctx.application.id)
    if (ctx.api_key.scopes != [LENDING_MPESA_REQUEST_SCOPE] or not ctx.api_key.prefix.startswith("ipb_test_")
            or ctx.api_key.expires_at is None
            or not binding_active(db, binding, ctx.application, get_contract(db, ctx.merchant.id))):
        raise HTTPException(403, "Reviewed lending test request permission required")
    return ctx, binding


def _create(db, access, kind, data, key):
    ctx, binding = access
    try:
        row = create_request(db, ctx=ctx, binding=binding, kind=kind, data=data, key=key, today=_today())
        result = request_payload(row, binding)
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409, "Test request unavailable or conflicting; inspect preflight or recover original reference") from None


@router.post("/disbursement", status_code=201)
def create_disbursement(data: DisbursementPreflight, db: Session = Depends(get_db),
                        access=Depends(request_context), key: str = Depends(idempotency_key)):
    return _create(db, access, "disbursement", data, key)


@router.post("/checkout", status_code=201)
def create_checkout(data: CheckoutPreflight, db: Session = Depends(get_db),
                    access=Depends(request_context), key: str = Depends(idempotency_key)):
    return _create(db, access, "checkout", data, key)


@router.get("")
def list_requests(limit: int = Query(50, ge=1, le=50), after: UUID | None = Query(None),
                  db: Session = Depends(get_db), access=Depends(request_context)):
    ctx, binding = access
    query = owned_query(ctx, binding)
    if after is not None:
        query = query.where(LendingMpesaRequest.id > str(after))
    rows = db.scalars(query.order_by(LendingMpesaRequest.id).limit(limit + 1)).all()
    items = [request_payload(row, binding) for row in rows[:limit]]
    return {"items": items, "next_cursor": items[-1]["id"] if len(rows) > limit else None}


@router.get("/recover")
def recover(reference: str = Query(pattern=REFERENCE), db: Session = Depends(get_db),
            access=Depends(request_context)):
    ctx, binding = access
    row = db.scalar(owned_query(ctx, binding).where(LendingMpesaRequest.reference == reference.upper()))
    if row is None:
        raise HTTPException(404, "Lending request not found")
    return request_payload(row, binding)


def _owned(db, access, request_id):
    ctx, binding = access
    row = db.scalar(owned_query(ctx, binding).where(LendingMpesaRequest.id == str(request_id)))
    if row is None:
        raise HTTPException(404, "Lending request not found")
    return row


@router.get("/events")
def history(limit: int = Query(50, ge=1, le=50),
            before: str | None = Query(None, pattern=r"^evt_[A-Za-z0-9]{1,32}$"),
            db: Session = Depends(get_db), access=Depends(request_context)):
    page = events.history(db, access[0], limit, before)
    if page is None:
        raise HTTPException(404, "Lending event not found")
    return page


@router.get("/delivery")
def delivery(event_id: str = Query(pattern=r"^evt_[A-Za-z0-9]{1,32}$"),
             db: Session = Depends(get_db), access=Depends(request_context)):
    from services.lending_delivery import monitor
    event = events.find(db, access[0], event_id)
    if event is None:
        raise HTTPException(404, "Lending event not found")
    return monitor(db, access[0], event)


@router.get("/webhook-preview")
def preview(event_id: str = Query(pattern=r"^evt_[A-Za-z0-9]{1,32}$"),
            db: Session = Depends(get_db), access=Depends(request_context)):
    event = events.find(db, access[0], event_id)
    if event is None:
        raise HTTPException(404, "Lending event not found")
    return events.fixture(event)


class Batch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_ids: list[UUID] = Field(min_length=1, max_length=20)


@router.post("/reconcile-batch")
def reconcile_batch(data: Batch, db: Session = Depends(get_db), access=Depends(request_context)):
    ctx, binding = access
    ids = [str(i) for i in data.request_ids]
    if len(set(ids)) != len(ids):
        raise HTTPException(422, "Duplicate request IDs")
    rows = {r.id: r for r in db.scalars(owned_query(ctx, binding).where(LendingMpesaRequest.id.in_(ids)))}
    if len(rows) != len(ids):
        raise HTTPException(404, "Lending request not found")
    today = _today()
    items = [reconcile_request(db, ctx=ctx, binding=binding, row=rows[i], today=today) for i in ids]
    return {"items": items, "review_required": sum(i["assessment"] == "review_required" for i in items),
            "financial_evidence": False, "reconciliation_complete": False}


@router.get("/{request_id}")
def retrieve(request_id: UUID, db: Session = Depends(get_db), access=Depends(request_context)):
    return request_payload(_owned(db, access, request_id), access[1])


@router.get("/{request_id}/reconciliation")
def reconcile(request_id: UUID, db: Session = Depends(get_db), access=Depends(request_context)):
    ctx, binding = access
    return reconcile_request(db, ctx=ctx, binding=binding, row=_owned(db, access, request_id), today=_today())


class Cancel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=0, le=1, strict=True)


@router.post("/{request_id}/cancel")
def cancel(request_id: UUID, data: Cancel, db: Session = Depends(get_db), access=Depends(request_context)):
    ctx, binding = access
    try:
        row = cancel_request(db, ctx=ctx, binding=binding, request_id=str(request_id), expected_version=data.expected_version)
        if row is None:
            raise HTTPException(404, "Lending request not found")
        result = request_payload(row, binding)
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409, "Lending request cancellation conflict") from None
