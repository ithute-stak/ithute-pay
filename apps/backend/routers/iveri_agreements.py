"""Dual-control iVeri rehearsal agreement administration."""
from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from database.models import Merchant, User
from database.models.iveri import IVeriAgreement
from database.session import get_db
from routers.merchant_network_admin import _network_admin
from services.audit import write_audit

router = APIRouter(prefix="/admin/iveri/agreements", tags=["iVeri test agreements"])
Rate = Annotated[Decimal, Field(ge=0, le=100, max_digits=7, decimal_places=4)]


class Terms(BaseModel):
    model_config = ConfigDict(extra="forbid")
    card_rate: Rate = Decimal("1")
    recurring_rate: Rate = Decimal("1")
    batch_rate: Rate = Decimal("1")
    pos_rate: Rate = Decimal("0.75")
    refund_fee: Decimal = Field(default=Decimal("5"), ge=0, max_digits=12, decimal_places=2)


def lock_merchant(db, merchant_id):
    merchant = db.scalar(select(Merchant).where(Merchant.id == merchant_id,
        Merchant.status == "active").with_for_update())
    if merchant is None:
        raise HTTPException(404, "Active merchant not found")
    return merchant


def summary(row):
    return {"id":row.id,"merchant_id":row.merchant_id,"version":row.version,"status":row.status,
        **{key: str(getattr(row,key)) for key in ("card_rate","recurring_rate","batch_rate","pos_rate","refund_fee")},
        "posting_enabled":False}


@router.get("/{merchant_id}")
def list_agreements(merchant_id: str, db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    lock_merchant(db, merchant_id)
    return [summary(row) for row in db.scalars(select(IVeriAgreement).where(
        IVeriAgreement.merchant_id == merchant_id).order_by(IVeriAgreement.version.desc()).limit(100))]


@router.post("/{merchant_id}", status_code=201)
def propose(merchant_id: str, terms: Terms, db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    lock_merchant(db, merchant_id)
    version = (db.scalar(select(func.max(IVeriAgreement.version)).where(
        IVeriAgreement.merchant_id == merchant_id)) or 0) + 1
    row = IVeriAgreement(merchant_id=merchant_id, version=version, status="draft",
        proposed_by=str(user.id), **terms.model_dump())
    db.add(row); db.flush()
    write_audit(db, actor_type="user", actor_id=str(user.id), action="iveri.agreement.proposed",
        resource_type="iveri_agreement", resource_id=row.id, merchant_id=merchant_id,
        metadata={"version":version})
    db.commit()
    return summary(row)


@router.post("/{merchant_id}/{agreement_id}/approve")
def approve(merchant_id: str, agreement_id: str, db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    lock_merchant(db, merchant_id)
    row = db.scalar(select(IVeriAgreement).where(IVeriAgreement.id == agreement_id,
        IVeriAgreement.merchant_id == merchant_id).with_for_update())
    if row is None:
        raise HTTPException(404, "Agreement not found")
    if row.status != "draft" or row.proposed_by == str(user.id):
        raise HTTPException(409, "Independent administrator approval required")
    current = db.scalars(select(IVeriAgreement).where(IVeriAgreement.merchant_id == merchant_id,
        IVeriAgreement.status == "approved").with_for_update()).all()
    if len(current) > 1 or any(x.version >= row.version for x in current):
        raise HTTPException(409, "Conflicting agreement version")
    for previous in current:
        previous.status = "retired"
    row.status = "approved"
    row.approved_by = str(user.id)
    row.approved_at = datetime.now(timezone.utc)
    write_audit(db, actor_type="user", actor_id=str(user.id), action="iveri.agreement.approved",
        resource_type="iveri_agreement", resource_id=row.id, merchant_id=merchant_id,
        metadata={"version":row.version,"retired_ids":[x.id for x in current]})
    db.commit()
    return summary(row)
