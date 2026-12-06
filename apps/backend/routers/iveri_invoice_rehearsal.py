"""Admin-only synthetic invoice rehearsal; never a real billing endpoint."""
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from database.models import User
from database.models.iveri_invoice_rehearsal import IVeriSyntheticInvoice as Invoice
from database.session import get_db
from routers.merchant_network_admin import _network_admin
from routers.iveri_settlements import ensure_scope
from routers.collections import CollectionRoute
from services.audit import write_audit
from providers.iveri.invoice_persistence import create_invoice, allocate_payment

router = APIRouter(route_class=CollectionRoute, tags=["Synthetic invoice rehearsal"])
PATH = "/admin/iveri/merchants/{merchant_id}/applications/{application_id}/synthetic-invoices"


class Amount(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference: UUID
    amount_minor: int = Field(strict=True, ge=1, le=999999999999)


def summary(row):
    return dict(id=row.id, reference=row.reference, source="synthetic_rehearsal",
                currency="LSL", simulated_total_minor=row.total_minor,
                simulated_paid_minor=row.paid_minor,
                simulated_outstanding_minor=row.total_minor-row.paid_minor,
                billable_minor=0, recognized_revenue_minor=0, invoice_issued=False,
                posting_enabled=False, execution_authorized=False)


@router.get(PATH)
def list_invoices(merchant_id: UUID, application_id: UUID, db: Session=Depends(get_db), user: User=Depends(_network_admin)):
    mid, aid = str(merchant_id), str(application_id)
    ensure_scope(db, mid, aid)
    rows = db.scalars(select(Invoice).where(Invoice.application_id == aid)
                      .order_by(Invoice.created_at.desc(), Invoice.id).limit(100)).all()
    return JSONResponse([summary(row) for row in rows], headers={"Cache-Control": "no-store"})


@router.post(PATH)
def prepare(merchant_id: UUID, application_id: UUID, data: Amount, db: Session=Depends(get_db), user: User=Depends(_network_admin)):
    mid, aid = str(merchant_id), str(application_id)
    ensure_scope(db, mid, aid)
    try:
        row = create_invoice(db, aid, str(data.reference), data.amount_minor)
        result = summary(row)
        write_audit(db, actor_type="user", actor_id=str(user.id), merchant_id=mid,
                    action="iveri.synthetic_invoice.prepared", resource_type="iveri_synthetic_invoice",
                    resource_id=row.id, metadata={"posting_enabled": False})
        db.commit()
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
    except (ValueError, IntegrityError):
        db.rollback()
        raise HTTPException(409, "Synthetic invoice conflict") from None


@router.post(PATH+"/{invoice_id}/payments")
def payment(merchant_id: UUID, application_id: UUID, invoice_id: UUID, data: Amount, db: Session=Depends(get_db), user: User=Depends(_network_admin)):
    mid, aid, iid = str(merchant_id), str(application_id), str(invoice_id)
    ensure_scope(db, mid, aid)
    try:
        p = allocate_payment(db, aid, iid, str(data.reference), data.amount_minor)
        row = db.scalar(select(Invoice).where(Invoice.application_id == aid, Invoice.id == iid))
        result = {**summary(row), "synthetic_payment_id": p.id}
        write_audit(db, actor_type="user", actor_id=str(user.id), merchant_id=mid,
                    action="iveri.synthetic_invoice.payment_rehearsed", resource_type="iveri_synthetic_invoice",
                    resource_id=iid, metadata={"posting_enabled": False, "synthetic_payment_id": p.id})
        db.commit()
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
    except (ValueError, IntegrityError):
        db.rollback()
        raise HTTPException(409, "Synthetic payment unavailable or conflicting") from None
