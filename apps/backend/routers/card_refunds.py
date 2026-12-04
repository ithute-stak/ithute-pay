"""Synthetic refund rehearsal API; no original enrollment or provider dispatch."""
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from core.access_control import MerchantContext, merchant_context, idempotency_key
from database.models import CardRefundOriginal, CardRefundDraft
from database.session import get_db
from services.collection_drafts import _scope
from services.card_refunds import reserve_refund, cancel_refund, refund_payload
from routers.collections import CollectionRoute

router=APIRouter(prefix="/payments/refund-fixtures",tags=["Refund rehearsals"],route_class=CollectionRoute)


def refund_context(ctx: MerchantContext=Depends(merchant_context)):
    if (set(ctx.api_key.scopes or [])!={"payments:refunds:test"}
            or ctx.application.environment!="test" or not ctx.api_key.prefix.startswith("ipb_test_")):
        raise HTTPException(403,"Dedicated refund rehearsal permission required")
    return ctx


class RefundCreate(BaseModel):
    model_config=ConfigDict(extra="forbid")
    amount_minor: int=Field(ge=1,le=9999999999,strict=True)


class RefundCancel(BaseModel):
    model_config=ConfigDict(extra="forbid")
    version: int=Field(ge=0,strict=True)


def originals(ctx):
    return select(CardRefundOriginal).where(CardRefundOriginal.application_id==ctx.application.id,
        CardRefundOriginal.application_id.in_(_scope(ctx.merchant.id,ctx.application.id)),
        CardRefundOriginal.source=="offline_fixture")


def owned(db,ctx,original_id):
    row=db.scalar(originals(ctx).where(CardRefundOriginal.id==str(original_id)))
    if row is None:
        raise HTTPException(404,"Refund fixture not found")
    return row


@router.get("")
def list_originals(limit: int=Query(50,ge=1,le=200),db: Session=Depends(get_db),
                   ctx: MerchantContext=Depends(refund_context)):
    rows=db.scalars(originals(ctx).order_by(CardRefundOriginal.created_at.desc(),CardRefundOriginal.id).limit(limit)).all()
    return [{"id":r.id,"reference":r.reference,"amount_minor":r.amount_minor,
        "reserved_minor":r.reserved_minor,"available_minor":r.amount_minor-r.reserved_minor,
        "currency":"LSL","source":"offline_fixture","execution_authorized":False} for r in rows]


@router.get("/{original_id}/refunds")
def list_refunds(original_id: UUID,limit: int=Query(50,ge=1,le=200),db: Session=Depends(get_db),
                 ctx: MerchantContext=Depends(refund_context)):
    original=owned(db,ctx,original_id)
    rows=db.scalars(select(CardRefundDraft).where(CardRefundDraft.original_id==original.id)
        .order_by(CardRefundDraft.created_at.desc(),CardRefundDraft.id).limit(limit)).all()
    return [refund_payload(r) for r in rows]


@router.post("/{original_id}/refunds")
def create(original_id: UUID,data: RefundCreate,db: Session=Depends(get_db),
           ctx: MerchantContext=Depends(refund_context),key: str=Depends(idempotency_key)):
    owned(db,ctx,original_id)
    try:
        result=refund_payload(reserve_refund(db,merchant_id=ctx.merchant.id,
            application_id=ctx.application.id,original_id=str(original_id),key=key,amount_minor=data.amount_minor))
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409,"Invalid or conflicting refund reservation") from None


@router.post("/{original_id}/refunds/{refund_id}/cancel")
def cancel(original_id: UUID,refund_id: UUID,data: RefundCancel,db: Session=Depends(get_db),
           ctx: MerchantContext=Depends(refund_context)):
    owned(db,ctx,original_id)
    if db.scalar(select(CardRefundDraft.id).where(CardRefundDraft.id==str(refund_id),
        CardRefundDraft.original_id==str(original_id))) is None:
        raise HTTPException(404,"Refund not found")
    try:
        result=refund_payload(cancel_refund(db,merchant_id=ctx.merchant.id,application_id=ctx.application.id,
            original_id=str(original_id),refund_id=str(refund_id),expected_version=data.version))
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409,"Refund state or version conflict") from None
