"""Unified test collection lifecycle; never dispatches or posts a payment."""
from uuid import UUID
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from core.access_control import MerchantContext, merchant_context, idempotency_key
from database.models import CollectionDraft
from database.schemas.collections import CollectionRequest, LoanRepaymentPreview, LenderSnapshotInput
from database.session import get_db
from services.mpesa_loan_collection_preview import BatchPreview, preview_batch
from services.mpesa_mandate_rehearsal import FixtureRegistration, register_fixture, list_fixtures, revoke_fixture
from services.collection_drafts import create_collection_draft, cancel_collection_draft, collection_payload, _scope


class CollectionRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        async def safe_handler(request):
            try:
                response = await handler(request)
            except RequestValidationError:
                response = JSONResponse({"detail":"Invalid collection request"},status_code=422)
            response.headers["Cache-Control"]="no-store"
            return response
        return safe_handler


router=APIRouter(prefix="/payments/collections",tags=["Collection rehearsals"],route_class=CollectionRoute)


def collection_context(ctx: MerchantContext=Depends(merchant_context)):
    if (set(ctx.api_key.scopes or []) != {"payments:collections:test"}
            or ctx.application.environment!="test" or not ctx.api_key.prefix.startswith("ipb_test_")):
        raise HTTPException(403,"Dedicated collection rehearsal permission required")
    return ctx


class CancelRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    version: int=Field(ge=0,strict=True)


def owned(db,ctx,draft_id):
    row=db.scalar(select(CollectionDraft).where(CollectionDraft.id==str(draft_id),
        CollectionDraft.application_id==ctx.application.id,
        CollectionDraft.application_id.in_(_scope(ctx.merchant.id,ctx.application.id))))
    if row is None:
        raise HTTPException(404,"Collection not found")
    return row


@router.post("")
def create(data: CollectionRequest, db: Session=Depends(get_db),
           ctx: MerchantContext=Depends(collection_context),key: str=Depends(idempotency_key)):
    try:
        row=create_collection_draft(db,merchant_id=ctx.merchant.id,application_id=ctx.application.id,
                                    key=key,request=data)
        result=collection_payload(row)
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409,"Invalid or conflicting collection terms") from None


@router.get("")
def list_drafts(limit: int=Query(50,ge=1,le=200),db: Session=Depends(get_db),
                ctx: MerchantContext=Depends(collection_context)):
    rows=db.scalars(select(CollectionDraft).where(CollectionDraft.application_id==ctx.application.id,
        CollectionDraft.application_id.in_(_scope(ctx.merchant.id,ctx.application.id))
    ).order_by(CollectionDraft.created_at.desc(),CollectionDraft.id).limit(limit)).all()
    return [collection_payload(row) for row in rows]


@router.get("/payfac-recurring-route-preview")
def payfac_recurring_route_preview(db: Session=Depends(get_db),
                                   ctx: MerchantContext=Depends(collection_context)):
    """Identity-only rehearsal using the authenticated application's own mapping."""
    from services.payfac_routing import resolve_recurring_route, PayfacRouteError
    try:
        route = resolve_recurring_route(db, merchant_id=ctx.merchant.id,
                                        application_id=ctx.application.id)
    except PayfacRouteError:
        # Do not expose master configuration or existence details to the tenant.
        raise HTTPException(409, "Reviewed PayFac recurring route unavailable") from None
    return {"source":"sandbox_rehearsal","provider_mode":"Test",
        "application_id":ctx.application.id,"merchant_sub_id":route.fixture.sub_id,
        "settlement_model":"provider_direct","provider_certified":False,
        "bank_accounts_verified":False,"mandate_verified":False,"execution_authorized":False,
        "dispatch_enabled":False,"posting_enabled":False,"live_enabled":False}


@router.post("/loan-repayment-preview")
def loan_repayment_preview(data: LoanRepaymentPreview, ctx: MerchantContext=Depends(collection_context)):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from services.collection_contract import preview_loan_repayment
    try:
        return preview_loan_repayment(data,merchant_id=ctx.merchant.id,application_id=ctx.application.id,
            today=datetime.now(ZoneInfo("Africa/Maseru")).date())
    except ValueError:
        raise HTTPException(422,"Invalid synthetic repayment snapshot") from None


def _business_date():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("Africa/Maseru")).date()


@router.post("/lender-snapshots")
def record_lender_snapshot(data: LenderSnapshotInput, db: Session=Depends(get_db),
                           ctx: MerchantContext=Depends(collection_context)):
    from services.lender_repayment_snapshots import submit_snapshot
    try:
        result=submit_snapshot(db,merchant_id=ctx.merchant.id,application_id=ctx.application.id,
            key_id=ctx.api_key.id,data=data,today=_business_date())
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409,"Lender snapshot unavailable or conflicting") from None


@router.post("/mpesa-batch-preview")
def mpesa_batch_preview(data: BatchPreview, db: Session=Depends(get_db),
                        ctx: MerchantContext=Depends(collection_context)):
    try:
        return preview_batch(db, merchant_id=ctx.merchant.id, application_id=ctx.application.id,
                             data=data, today=_business_date())
    except ValueError:
        raise HTTPException(409, "M-PESA batch preview unavailable or conflicting") from None


@router.get("/mpesa-collection-schedule")
def mpesa_collection_schedule(horizon_days: int=Query(7, ge=0, le=31),
                              limit: int=Query(50, ge=1, le=50),
                              after: UUID | None=Query(None),
                              db: Session=Depends(get_db),
                              ctx: MerchantContext=Depends(collection_context)):
    from services.mpesa_collection_schedule import discover_schedule
    try:
        return discover_schedule(db, merchant_id=ctx.merchant.id, application_id=ctx.application.id,
            today=_business_date(), horizon_days=horizon_days, limit=limit, after=after)
    except ValueError:
        raise HTTPException(409, "M-PESA collection schedule unavailable or conflicting") from None


@router.get("/lender-snapshots/{loan_reference}")
def read_lender_snapshot(loan_reference: UUID,db: Session=Depends(get_db),
                         ctx: MerchantContext=Depends(collection_context)):
    from services.lender_repayment_snapshots import latest_snapshot
    result=latest_snapshot(db,merchant_id=ctx.merchant.id,application_id=ctx.application.id,
        loan_reference=str(loan_reference),today=_business_date())
    if result is None:
        raise HTTPException(404,"Lender snapshot unavailable")
    return result


class PayfacLoanHoldRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    loan_reference: UUID
    draft_id: UUID
    expected_snapshot_version: int=Field(gt=0,le=2147483647,strict=True)
    expected_snapshot_fingerprint: str=Field(pattern=r"^[0-9a-f]{64}$")
    expected_installment_version: int=Field(ge=0,le=2147483646,strict=True)
    confirm_synthetic_only: Literal[True]


@router.post("/payfac-loan-holds")
def reserve_payfac_loan(data: PayfacLoanHoldRequest,db: Session=Depends(get_db),
                        ctx: MerchantContext=Depends(collection_context)):
    from services.payfac_loan_reconciliation import reserve_bound_loan
    try:
        result=reserve_bound_loan(db,merchant_id=ctx.merchant.id,application_id=ctx.application.id,
            today=_business_date(),**data.model_dump(mode="json"))
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409,"PayFac loan reservation unavailable or conflicting") from None


@router.get("/payfac-loan-holds/{loan_reference}")
def payfac_loan_reconciliation(loan_reference: UUID,db: Session=Depends(get_db),
                                ctx: MerchantContext=Depends(collection_context)):
    from services.payfac_loan_reconciliation import read_bound_loan
    try:
        result=read_bound_loan(db,merchant_id=ctx.merchant.id,application_id=ctx.application.id,
            loan_reference=str(loan_reference))
    except ValueError:
        raise HTTPException(409,"PayFac loan evidence requires review") from None
    if result is None:
        raise HTTPException(404,"PayFac loan hold unavailable")
    return result


@router.post("/mpesa-mandate-fixtures")
def register_mpesa_fixture(data: FixtureRegistration, db: Session=Depends(get_db),
                           ctx: MerchantContext=Depends(collection_context)):
    try:
        result = register_fixture(db, merchant_id=ctx.merchant.id, application_id=ctx.application.id,
                                  data=data, today=_business_date())
        db.commit()
        return result
    except (ValueError, IntegrityError):
        db.rollback()
        raise HTTPException(409, "Offline mandate registration unavailable or conflicting") from None


@router.get("/mpesa-mandate-fixtures")
def read_mpesa_fixtures(limit: int=Query(50, ge=1, le=50), after: UUID | None=Query(None),
                        db: Session=Depends(get_db), ctx: MerchantContext=Depends(collection_context)):
    try:
        return list_fixtures(db, merchant_id=ctx.merchant.id, application_id=ctx.application.id,
                             limit=limit, after=after)
    except ValueError:
        raise HTTPException(409, "Offline mandate fixtures unavailable") from None


@router.post("/mpesa-mandate-fixtures/{mandate_id}/revoke")
def revoke_mpesa_fixture(mandate_id: UUID, db: Session=Depends(get_db),
                         ctx: MerchantContext=Depends(collection_context)):
    try:
        result = revoke_fixture(db, merchant_id=ctx.merchant.id, application_id=ctx.application.id,
                                mandate_id=mandate_id)
        if result is None:
            raise HTTPException(404, "Offline mandate fixture not found")
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409, "Offline mandate revocation unavailable") from None


@router.get("/{draft_id}")
def retrieve(draft_id: UUID,db: Session=Depends(get_db),ctx: MerchantContext=Depends(collection_context)):
    return collection_payload(owned(db,ctx,draft_id))


@router.post("/{draft_id}/cancel")
def cancel(draft_id: UUID,data: CancelRequest,db: Session=Depends(get_db),
           ctx: MerchantContext=Depends(collection_context)):
    owned(db,ctx,draft_id)
    if not cancel_collection_draft(db,merchant_id=ctx.merchant.id,application_id=ctx.application.id,
                                   draft_id=str(draft_id),expected_version=data.version):
        db.rollback()
        raise HTTPException(409,"Collection state or version conflict")
    db.commit()
    return collection_payload(owned(db,ctx,draft_id))
