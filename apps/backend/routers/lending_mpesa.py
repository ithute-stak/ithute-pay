"""Developer preflights for independently reviewed test lending companies."""
from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.access_control import MerchantContext, merchant_context
from core.developer_scopes import LENDING_MPESA_SCOPE
from database.models import MpesaDirectDisbursementPlan
from database.session import get_db
from routers.collections import CollectionRoute
from services.lending_company import binding_active, find_binding, get_contract
from services.lending_mpesa_preflight import (
    CheckoutPreflight, DisbursementPreflight, REFERENCE, checkout_preflight,
    disbursement_preflight, plan_payload,
)

router = APIRouter(prefix="/payments/lending/mpesa", tags=["Lending M-PESA rehearsals"],
                   route_class=CollectionRoute)


def company_context(ctx: MerchantContext = Depends(merchant_context), db: Session = Depends(get_db)):
    binding = find_binding(db, ctx.application.id)
    if (set(ctx.api_key.scopes or []) != {LENDING_MPESA_SCOPE}
            or not ctx.api_key.prefix.startswith("ipb_test_")
            or ctx.api_key.expires_at is None
            or not binding_active(db, binding, ctx.application, get_contract(db, ctx.merchant.id))):
        raise HTTPException(403, "Reviewed lending test permission required")
    return ctx, binding


def _today():
    return datetime.now(ZoneInfo("Africa/Maseru")).date()


@router.post("/disbursement-preview")
def disbursement(data: DisbursementPreflight, db: Session = Depends(get_db),
                 access=Depends(company_context)):
    ctx, binding = access
    try:
        return disbursement_preflight(db, merchant_id=ctx.merchant.id,
            application_id=ctx.application.id, binding=binding, data=data, today=_today())
    except ValueError:
        raise HTTPException(409, "Disbursement preflight unavailable or conflicting") from None


@router.post("/checkout-preview")
def checkout(data: CheckoutPreflight, db: Session = Depends(get_db),
             access=Depends(company_context)):
    ctx, binding = access
    try:
        return checkout_preflight(db, merchant_id=ctx.merchant.id,
            application_id=ctx.application.id, binding=binding, data=data, today=_today())
    except ValueError:
        raise HTTPException(409, "Checkout preflight unavailable or conflicting") from None


def _plans(db, ctx):
    return select(MpesaDirectDisbursementPlan).where(
        MpesaDirectDisbursementPlan.company_id == ctx.merchant.id,
        MpesaDirectDisbursementPlan.application_id == ctx.application.id,
        MpesaDirectDisbursementPlan.environment == "sandbox")


@router.get("/disbursement-plans")
def recover_plan(reference: str = Query(pattern=REFERENCE), db: Session = Depends(get_db),
                 access=Depends(company_context)):
    ctx, binding = access
    row = db.scalar(_plans(db, ctx).where(
        MpesaDirectDisbursementPlan.source_reference == reference.upper()))
    if row is None:
        raise HTTPException(404, "Disbursement plan not found")
    return plan_payload(row, binding)


@router.get("/disbursement-plans/{plan_id}")
def retrieve_plan(plan_id: UUID, db: Session = Depends(get_db), access=Depends(company_context)):
    ctx, binding = access
    row = db.scalar(_plans(db, ctx).where(MpesaDirectDisbursementPlan.id == str(plan_id)))
    if row is None:
        raise HTTPException(404, "Disbursement plan not found")
    return plan_payload(row, binding)
