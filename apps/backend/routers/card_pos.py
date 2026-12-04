"""POS rehearsal API; no device enrollment, card data or execution."""
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from core.access_control import MerchantContext, merchant_context, idempotency_key
from database.models import CardPOSTerminal, CardPOSSale
from database.session import get_db
from services.collection_drafts import _scope
from services.card_pos import prepare_sale, revoke_terminal
from routers.collections import CollectionRoute

router=APIRouter(prefix="/payments/pos-terminals",tags=["POS rehearsals"],route_class=CollectionRoute)

def pos_context(ctx: MerchantContext=Depends(merchant_context)):
    if (set(ctx.api_key.scopes or [])!={"payments:pos:test"}
            or ctx.application.environment!="test" or not ctx.api_key.prefix.startswith("ipb_test_")):
        raise HTTPException(403,"Dedicated POS rehearsal permission required")
    return ctx

class SaleCreate(BaseModel):
    model_config=ConfigDict(extra="forbid")
    reference: str=Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")
    amount_minor: int=Field(ge=1,le=9999999999,strict=True)

class TerminalRevoke(BaseModel):
    model_config=ConfigDict(extra="forbid")
    version: int=Field(ge=0,strict=True)

def scoped(ctx):
    return select(CardPOSTerminal).where(CardPOSTerminal.application_id==ctx.application.id,
        CardPOSTerminal.application_id.in_(_scope(ctx.merchant.id,ctx.application.id)))

def owned(db,ctx,terminal_id):
    row=db.scalar(scoped(ctx).where(CardPOSTerminal.id==str(terminal_id)))
    if row is None:
        raise HTTPException(404,"Terminal not found")
    return row

def terminal_payload(row):
    return {"id":row.id,"terminal_code":row.terminal_code,"device_make":row.device_make,
        "device_model":row.device_model,"state":row.state,"version":row.version,
        "device_certified":False,"execution_authorized":False}

def sale_payload(row):
    return {"id":row.id,"terminal_id":row.terminal_id,"reference":row.reference,
        "amount_minor":row.amount_minor,"currency":"LSL","state":row.state,
        "device_certified":False,"execution_authorized":False,"dispatch_enabled":False,"posting_enabled":False}

@router.get("")
def list_terminals(limit: int=Query(50,ge=1,le=200),db: Session=Depends(get_db),ctx: MerchantContext=Depends(pos_context)):
    return [terminal_payload(r) for r in db.scalars(scoped(ctx).order_by(CardPOSTerminal.created_at.desc(),CardPOSTerminal.id).limit(limit)).all()]

@router.get("/{terminal_id}/sales")
def list_sales(terminal_id: UUID,limit: int=Query(50,ge=1,le=200),db: Session=Depends(get_db),ctx: MerchantContext=Depends(pos_context)):
    terminal=owned(db,ctx,terminal_id)
    rows=db.scalars(select(CardPOSSale).where(CardPOSSale.terminal_id==terminal.id)
        .order_by(CardPOSSale.created_at.desc(),CardPOSSale.id).limit(limit)).all()
    return [sale_payload(r) for r in rows]

@router.post("/{terminal_id}/sales")
def create(terminal_id: UUID,data: SaleCreate,db: Session=Depends(get_db),ctx: MerchantContext=Depends(pos_context),
           key: str=Depends(idempotency_key)):
    owned(db,ctx,terminal_id)
    try:
        result=sale_payload(prepare_sale(db,merchant_id=ctx.merchant.id,application_id=ctx.application.id,
            terminal_id=str(terminal_id),key=key,reference=data.reference,amount_minor=data.amount_minor))
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409,"Invalid or conflicting POS sale") from None

@router.post("/{terminal_id}/revoke")
def revoke(terminal_id: UUID,data: TerminalRevoke,db: Session=Depends(get_db),ctx: MerchantContext=Depends(pos_context)):
    owned(db,ctx,terminal_id)
    try:
        result=terminal_payload(revoke_terminal(db,merchant_id=ctx.merchant.id,application_id=ctx.application.id,
            terminal_id=str(terminal_id),expected_version=data.version))
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409,"Terminal state or version conflict") from None
