"""Batch rehearsal API. No payment execution or provider upload."""
from datetime import date
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from core.access_control import MerchantContext, merchant_context, idempotency_key
from database.models import CardBatch
from database.session import get_db
from services.collection_drafts import _scope
from services.card_batches import prepare_batch_run, get_batch, batch_payload
from routers.collections import CollectionRoute

router=APIRouter(prefix="/payments/batches",tags=["Batch rehearsals"],route_class=CollectionRoute)


def batch_context(ctx: MerchantContext=Depends(merchant_context)):
    if (set(ctx.api_key.scopes or [])!={"payments:batches:test"}
            or ctx.application.environment!="test" or not ctx.api_key.prefix.startswith("ipb_test_")):
        raise HTTPException(403,"Dedicated batch rehearsal permission required")
    return ctx


class BatchCreate(BaseModel):
    model_config=ConfigDict(extra="forbid")
    due_on: date
    limit: int=Field(default=100,ge=1,le=200,strict=True)


@router.post("")
def create(data: BatchCreate,db: Session=Depends(get_db),
           ctx: MerchantContext=Depends(batch_context),key: str=Depends(idempotency_key)):
    try:
        result=prepare_batch_run(db,merchant_id=ctx.merchant.id,application_id=ctx.application.id,
                                 key=key,today=data.due_on,limit=data.limit)
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409,"Invalid or conflicting batch terms") from None


@router.get("")
def list_batches(limit: int=Query(20,ge=1,le=50),db: Session=Depends(get_db),
                 ctx: MerchantContext=Depends(batch_context)):
    rows=db.scalars(select(CardBatch).where(CardBatch.application_id==ctx.application.id,
        CardBatch.application_id.in_(_scope(ctx.merchant.id,ctx.application.id))
    ).order_by(CardBatch.created_at.desc(),CardBatch.id).limit(limit)).all()
    return [{k:v for k,v in batch_payload(db,row).items() if k!="items"} for row in rows]


@router.get("/{batch_id}")
def retrieve(batch_id: UUID,db: Session=Depends(get_db),ctx: MerchantContext=Depends(batch_context)):
    try:
        return get_batch(db,merchant_id=ctx.merchant.id,application_id=ctx.application.id,batch_id=str(batch_id))
    except ValueError:
        raise HTTPException(404,"Batch not found") from None
