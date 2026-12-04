"""Card request rehearsal endpoints. No public checkout URL is issued."""
from datetime import date, datetime
from zoneinfo import ZoneInfo
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from core.access_control import MerchantContext, merchant_context, idempotency_key
from database.models import CardPaymentRequest
from database.session import get_db
from services.collection_drafts import _scope
from services.card_payment_requests import create_request, cancel_request, request_payload
from routers.collections import CollectionRoute

router=APIRouter(prefix="/payments/card-requests",tags=["Card request rehearsals"],route_class=CollectionRoute)

def today():
    return datetime.now(ZoneInfo("Africa/Maseru")).date()

def request_context(ctx: MerchantContext=Depends(merchant_context)):
    if (set(ctx.api_key.scopes or [])!={"payments:requests:test"}
            or ctx.application.environment!="test" or not ctx.api_key.prefix.startswith("ipb_test_")):
        raise HTTPException(403,"Dedicated payment request rehearsal permission required")
    return ctx

class RequestCreate(BaseModel):
    model_config=ConfigDict(extra="forbid")
    customer_id: UUID
    reference: str=Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")
    amount_minor: int=Field(ge=1,le=9999999999,strict=True)
    expires_on: date

class RequestCancel(BaseModel):
    model_config=ConfigDict(extra="forbid")
    version: int=Field(ge=0,strict=True)

def scoped(ctx):
    return select(CardPaymentRequest).where(
        CardPaymentRequest.application_id==ctx.application.id,
        CardPaymentRequest.application_id.in_(_scope(ctx.merchant.id,ctx.application.id)))

def owned(db,ctx,request_id):
    row=db.scalar(scoped(ctx).where(CardPaymentRequest.id==str(request_id)))
    if row is None:
        raise HTTPException(404,"Payment request not found")
    return row

@router.post("")
def create(data: RequestCreate,db: Session=Depends(get_db),ctx: MerchantContext=Depends(request_context),
           key: str=Depends(idempotency_key)):
    day=today()
    try:
        row=create_request(db,merchant_id=ctx.merchant.id,application_id=ctx.application.id,
            customer_id=str(data.customer_id),key=key,reference=data.reference,
            amount_minor=data.amount_minor,today=day,expires_on=data.expires_on)
        result=request_payload(row,day)
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409,"Invalid or conflicting payment request") from None

@router.get("")
def list_requests(limit: int=Query(50,ge=1,le=200),db: Session=Depends(get_db),
                  ctx: MerchantContext=Depends(request_context)):
    day=today()
    rows=db.scalars(scoped(ctx).order_by(CardPaymentRequest.created_at.desc(),CardPaymentRequest.id).limit(limit)).all()
    return [request_payload(row,day) for row in rows]

@router.get("/{request_id}")
def retrieve(request_id: UUID,db: Session=Depends(get_db),ctx: MerchantContext=Depends(request_context)):
    return request_payload(owned(db,ctx,request_id),today())

@router.post("/{request_id}/cancel")
def cancel(request_id: UUID,data: RequestCancel,db: Session=Depends(get_db),ctx: MerchantContext=Depends(request_context)):
    owned(db,ctx,request_id)
    try:
        row=cancel_request(db,merchant_id=ctx.merchant.id,application_id=ctx.application.id,
            request_id=str(request_id),expected_version=data.version)
        result=request_payload(row,today())
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409,"Payment request state or version conflict") from None
