"""Customer registry rehearsal API; no payment authorization."""
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query, Path
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from core.access_control import MerchantContext, merchant_context, idempotency_key
from database.models import PaymentCustomer, PaymentToken
from services.payment_tokens import token_payload, revoke_fixture
from database.session import get_db
from services.collection_drafts import _scope
from services.payment_customers import register_customer, get_customer, disable_customer, customer_payload
from routers.collections import CollectionRoute

router=APIRouter(prefix="/customers",tags=["Customer rehearsals"],route_class=CollectionRoute)


def customer_context(ctx: MerchantContext=Depends(merchant_context)):
    if (set(ctx.api_key.scopes or [])!={"payments:customers:test"}
            or ctx.application.environment!="test" or not ctx.api_key.prefix.startswith("ipb_test_")):
        raise HTTPException(403,"Dedicated customer rehearsal permission required")
    return ctx


class CustomerCreate(BaseModel):
    model_config=ConfigDict(extra="forbid")
    external_reference: str=Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")


class CustomerDisable(BaseModel):
    model_config=ConfigDict(extra="forbid")
    version: int=Field(ge=0,strict=True)


def owned(db,ctx,customer_id):
    row=get_customer(db,merchant_id=ctx.merchant.id,application_id=ctx.application.id,customer_id=str(customer_id))
    if row is None:
        raise HTTPException(404,"Customer not found")
    return row


@router.post("")
def create(data: CustomerCreate,db: Session=Depends(get_db),
           ctx: MerchantContext=Depends(customer_context),key: str=Depends(idempotency_key)):
    try:
        row=register_customer(db,merchant_id=ctx.merchant.id,application_id=ctx.application.id,
                              key=key,external_reference=data.external_reference)
        result=customer_payload(row)
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409,"Invalid or conflicting customer identity") from None


@router.get("")
def list_customers(limit: int=Query(50,ge=1,le=200),db: Session=Depends(get_db),
                   ctx: MerchantContext=Depends(customer_context)):
    rows=db.scalars(select(PaymentCustomer).where(PaymentCustomer.application_id==ctx.application.id,
        PaymentCustomer.application_id.in_(_scope(ctx.merchant.id,ctx.application.id))
    ).order_by(PaymentCustomer.created_at.desc(),PaymentCustomer.id).limit(limit)).all()
    return [customer_payload(row) for row in rows]


@router.get("/{customer_id}")
def retrieve(customer_id: UUID,db: Session=Depends(get_db),ctx: MerchantContext=Depends(customer_context)):
    return customer_payload(owned(db,ctx,customer_id))


@router.post("/{customer_id}/disable")
def disable(customer_id: UUID,data: CustomerDisable,db: Session=Depends(get_db),
            ctx: MerchantContext=Depends(customer_context)):
    owned(db,ctx,customer_id)
    if not disable_customer(db,merchant_id=ctx.merchant.id,application_id=ctx.application.id,
                            customer_id=str(customer_id),expected_version=data.version):
        db.rollback()
        raise HTTPException(409,"Customer state or version conflict")
    db.commit()
    return customer_payload(owned(db,ctx,customer_id))


@router.get("/{customer_id}/payment-methods")
def list_payment_methods(customer_id: UUID,limit: int=Query(50,ge=1,le=200),
                         db: Session=Depends(get_db),ctx: MerchantContext=Depends(customer_context)):
    owned(db,ctx,customer_id)
    rows=db.scalars(select(PaymentToken).where(
        PaymentToken.application_id==ctx.application.id,
        PaymentToken.customer_id==str(customer_id)
    ).order_by(PaymentToken.created_at.desc(),PaymentToken.id).limit(limit)).all()
    return [token_payload(row) for row in rows]


@router.post("/{customer_id}/payment-methods/{public_token}/revoke")
def revoke_payment_method(customer_id: UUID,data: CustomerDisable,
                          public_token: str=Path(pattern=r"^tok_[A-Za-z0-9_-]{24,64}$"),
                          db: Session=Depends(get_db),ctx: MerchantContext=Depends(customer_context)):
    owned(db,ctx,customer_id)
    row=db.scalar(select(PaymentToken.id).where(PaymentToken.application_id==ctx.application.id,
        PaymentToken.customer_id==str(customer_id),PaymentToken.public_token==public_token))
    if row is None:
        raise HTTPException(404,"Payment method not found")
    try:
        result=token_payload(revoke_fixture(db,merchant_id=ctx.merchant.id,
            application_id=ctx.application.id,customer_id=str(customer_id),
            public_token=public_token,expected_version=data.version))
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409,"Payment method state or version conflict") from None


class CardStatus(BaseModel):
    customer_id: UUID
    customer_state: str
    fixtures: int
    revoked: int
    payment_enabled: bool = False


@router.get("/{customer_id}/card-status")
def card_status(customer_id: UUID, db: Session = Depends(get_db),
                ctx: MerchantContext = Depends(customer_context)) -> CardStatus:
    """Synthetic inventory only. Counts never establish consent or debit authority."""
    customer = owned(db, ctx, customer_id)
    counts = dict(db.execute(select(PaymentToken.state, func.count()).where(
        PaymentToken.application_id == ctx.application.id,
        PaymentToken.customer_id == str(customer_id)
    ).group_by(PaymentToken.state)).all())
    return CardStatus(customer_id=customer_id, customer_state=customer.state,
                      fixtures=counts.get("fixture", 0), revoked=counts.get("revoked", 0))


@router.get("/{customer_id}/payment-methods/{public_token}")
def payment_method(customer_id: UUID,
                   public_token: str = Path(pattern=r"^tok_[A-Za-z0-9_-]{24,64}$"),
                   db: Session = Depends(get_db), ctx: MerchantContext = Depends(customer_context)):
    """Retrieve a synthetic method by its public alias within this customer and application."""
    owned(db, ctx, customer_id)
    row = db.scalar(select(PaymentToken).where(
        PaymentToken.application_id == ctx.application.id,
        PaymentToken.customer_id == str(customer_id),
        PaymentToken.public_token == public_token))
    if row is None:
        raise HTTPException(404, "Payment method not found")
    return token_payload(row)
