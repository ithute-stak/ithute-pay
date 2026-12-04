"""Test-only merchant draft API; no provider dispatch."""
from decimal import Decimal
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from core.access_control import MerchantContext, merchant_context, idempotency_key
from database.models import IVeriTransactionDraft
from database.session import get_db
from providers.iveri.draft_service import create_draft, transition

router = APIRouter(prefix="/iveri/drafts", tags=["iVeri test drafts"])


def draft_context(ctx: MerchantContext = Depends(merchant_context)):
    if (ctx.application.environment != "test"
            or not ctx.api_key.prefix.startswith("ipb_test_")
            or "iveri:drafts" not in (ctx.api_key.scopes or [])):
        raise HTTPException(403, "Explicit iVeri test draft permission required")
    return ctx


class DraftCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")
    amount: Decimal = Field(gt=0, max_digits=10, decimal_places=2)


class DraftTransition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=0)
    target: Literal["review", "cancelled"]


def payload(row):
    return {"id": row.id, "reference": row.reference,
            "amount": format(Decimal(row.amount_minor) / 100, ".2f"),
            "currency": row.currency, "state": row.state, "version": row.version,
            "dispatch_enabled": False}


def owned(db, ctx, draft_id):
    row = db.scalar(select(IVeriTransactionDraft).where(
        IVeriTransactionDraft.id == draft_id,
        IVeriTransactionDraft.application_id == ctx.application.id))
    if row is None:
        raise HTTPException(404, "Draft not found")
    return row


@router.post("")
def create(data: DraftCreate, db: Session = Depends(get_db),
           ctx: MerchantContext = Depends(draft_context), key: str = Depends(idempotency_key)):
    try:
        row = create_draft(db, merchant_id=ctx.merchant.id, application_id=ctx.application.id,
                           key=key, reference=data.reference, amount=data.amount)
        result = payload(row)
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409, "Invalid or conflicting draft terms") from None


@router.get("")
def list_drafts(limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db),
                ctx: MerchantContext = Depends(draft_context)):
    rows = db.scalars(select(IVeriTransactionDraft).where(
        IVeriTransactionDraft.application_id == ctx.application.id
    ).order_by(IVeriTransactionDraft.created_at.desc(), IVeriTransactionDraft.id).limit(limit)).all()
    return [payload(row) for row in rows]


@router.get("/{draft_id}")
def retrieve(draft_id: str, db: Session = Depends(get_db), ctx: MerchantContext = Depends(draft_context)):
    return payload(owned(db, ctx, draft_id))


@router.post("/{draft_id}/transition")
def change(draft_id: str, data: DraftTransition, db: Session = Depends(get_db),
           ctx: MerchantContext = Depends(draft_context)):
    owned(db, ctx, draft_id)
    if not transition(db, merchant_id=ctx.merchant.id, application_id=ctx.application.id,
                      draft_id=draft_id, expected_version=data.version, target=data.target):
        db.rollback()
        raise HTTPException(409, "Draft state or version conflict")
    db.commit()
    return payload(owned(db, ctx, draft_id))
