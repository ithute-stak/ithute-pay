"""Non-billable monthly preview administration."""
from datetime import date
from typing import Literal
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from database.models import User, IVeriBillingPreview
from database.models.iveri_billing import IVeriBillingReview
from database.session import get_db
from core.access_control import get_current_active_user
from routers.tenant_portal import _financial_reporting_access
from routers.merchant_network_admin import _network_admin
from routers.iveri_settlements import ensure_scope
from routers.collections import CollectionRoute
from services.audit import write_audit
from providers.iveri.billing_previews import prepare_billing_preview, retrieve_billing_preview
from providers.iveri.billing_corrections import correct_preview
from providers.iveri.billing_reviews import submit_review, decide_review, review_payload

router=APIRouter(route_class=CollectionRoute,tags=["iVeri billing previews"])
PATH="/admin/iveri/merchants/{merchant_id}/applications/{application_id}/billing-previews"


class Prepare(BaseModel):
    model_config=ConfigDict(extra="forbid")
    month: date


class Review(BaseModel):
    model_config=ConfigDict(extra="forbid")
    version: int=Field(strict=True,ge=0)
    reason: Literal["evidence_matched","history_changed","evidence_incomplete","other_discrepancy"]


def summary(row):
    return {"id":row.id,"revision":row.revision,"starts_on":row.starts_on.isoformat(),"ends_on":row.ends_on.isoformat(),
        "quoted_count":row.quoted_count,"quoted_commission_minor":row.quoted_commission_minor,
        "evidence_sha256":row.evidence_sha256,"billable_minor":0,"invoice_issued":False,"posting_enabled":False}


@router.get(PATH)
def list_previews(merchant_id: UUID,application_id: UUID,db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    mid,aid=str(merchant_id),str(application_id)
    ensure_scope(db,mid,aid)
    rows=db.scalars(select(IVeriBillingPreview).where(IVeriBillingPreview.application_id==aid)
        .order_by(IVeriBillingPreview.starts_on.desc(),IVeriBillingPreview.revision.desc()).limit(100)).all()
    return JSONResponse([summary(row) for row in rows],headers={"Cache-Control":"no-store"})


@router.post(PATH)
def prepare(merchant_id: UUID,application_id: UUID,data: Prepare,db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    mid,aid=str(merchant_id),str(application_id)
    ensure_scope(db,mid,aid)
    try:
        row=prepare_billing_preview(db,merchant_id=mid,application_id=aid,month=data.month)
        result=summary(row)
        write_audit(db,actor_type="user",actor_id=str(user.id),merchant_id=mid,
            action="iveri.billing.preview_prepared",resource_type="iveri_billing_preview",
            resource_id=row.id,metadata={"month":data.month.isoformat(),"posting_enabled":False})
        db.commit()
        return result
    except (ValueError,OverflowError):
        db.rollback()
        raise HTTPException(409,"Invalid month or conflicting preview history") from None


@router.get(PATH+"/{preview_id}")
def detail(merchant_id: UUID,application_id: UUID,preview_id: UUID,db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    mid,aid,pid=str(merchant_id),str(application_id),str(preview_id)
    ensure_scope(db,mid,aid)
    try:
        result=retrieve_billing_preview(db,merchant_id=mid,application_id=aid,preview_id=pid)
        row=db.get(IVeriBillingReview,pid)
        if row is not None and row.evidence_sha256!=result["evidence_sha256"]:
            raise ValueError("Review evidence mismatch")
        result["review"]=review_payload(row) if row else None
        return JSONResponse(result,headers={"Cache-Control":"no-store"})
    except ValueError:
        raise HTTPException(404,"Unavailable preview evidence") from None


@router.post(PATH+"/{preview_id}/submit")
def submit(merchant_id: UUID,application_id: UUID,preview_id: UUID,db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    mid,aid,pid=str(merchant_id),str(application_id),str(preview_id)
    ensure_scope(db,mid,aid)
    try:
        row=submit_review(db,merchant_id=mid,application_id=aid,preview_id=pid,submitted_by=str(user.id))
        result=review_payload(row)
        write_audit(db,actor_type="user",actor_id=str(user.id),merchant_id=mid,
            action="iveri.billing.review_submitted",resource_type="iveri_billing_preview",
            resource_id=pid,metadata={"posting_enabled":False})
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409,"Review submission unavailable") from None


@router.post(PATH+"/{preview_id}/review")
def review(merchant_id: UUID,application_id: UUID,preview_id: UUID,data: Review,
           db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    mid,aid,pid=str(merchant_id),str(application_id),str(preview_id)
    ensure_scope(db,mid,aid)
    try:
        row=decide_review(db,merchant_id=mid,application_id=aid,preview_id=pid,
            reviewed_by=str(user.id),expected_version=data.version,reason=data.reason)
        result=review_payload(row)
        write_audit(db,actor_type="user",actor_id=str(user.id),merchant_id=mid,
            action="iveri.billing.review_recorded",resource_type="iveri_billing_preview",
            resource_id=pid,metadata={"reason":data.reason,"posting_enabled":False})
        db.commit()
        return result
    except (ValueError,OverflowError):
        db.rollback()
        raise HTTPException(409,"Independent review unavailable or evidence changed") from None


# Merchant users may inspect independently reviewed historical previews, never
# pending or rejected evidence. Review is historical, not current verification.
MERCHANT_PATH="/tenant-portal/merchants/{merchant_id}/applications/{application_id}/iveri/billing-previews"


@router.get(MERCHANT_PATH)
def merchant_previews(merchant_id: UUID,application_id: UUID,db: Session=Depends(get_db),user: User=Depends(get_current_active_user)):
    mid,aid=str(merchant_id),str(application_id)
    _financial_reporting_access(db,user,mid)
    ensure_scope(db,mid,aid)
    rows=db.execute(select(IVeriBillingPreview,IVeriBillingReview)
        .join(IVeriBillingReview,IVeriBillingReview.preview_id==IVeriBillingPreview.id)
        .where(IVeriBillingPreview.application_id==aid,IVeriBillingReview.state=="reviewed",
               IVeriBillingReview.evidence_sha256==IVeriBillingPreview.evidence_sha256)
        .order_by(IVeriBillingPreview.starts_on.desc(),IVeriBillingPreview.revision.desc()).limit(100)).all()
    return JSONResponse([{**summary(row),"review_state":"reviewed","historical_preview":True}
        for row,review_row in rows],headers={"Cache-Control":"no-store"})


@router.get(MERCHANT_PATH+"/{preview_id}")
def merchant_preview_detail(merchant_id: UUID,application_id: UUID,preview_id: UUID,
                            db: Session=Depends(get_db),user: User=Depends(get_current_active_user)):
    mid,aid,pid=str(merchant_id),str(application_id),str(preview_id)
    _financial_reporting_access(db,user,mid)
    ensure_scope(db,mid,aid)
    try:
        result=retrieve_billing_preview(db,merchant_id=mid,application_id=aid,preview_id=pid)
        review_row=db.get(IVeriBillingReview,pid,populate_existing=True)
        if (review_row is None or review_row.state!="reviewed"
                or review_row.evidence_sha256!=result["evidence_sha256"]):
            raise ValueError("Reviewed preview unavailable")
        result.pop("supersedes_id",None)
        result["review_state"]="reviewed"
        result["historical_preview"]=True
        return JSONResponse(result,headers={"Cache-Control":"no-store"})
    except ValueError:
        raise HTTPException(404,"Reviewed preview unavailable") from None


class Correction(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_digest: str=Field(pattern=r"^[a-f0-9]{64}$")


@router.post(PATH+"/{preview_id}/correct")
def correct(merchant_id: UUID,application_id: UUID,preview_id: UUID,data: Correction,
            db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    mid,aid,pid=str(merchant_id),str(application_id),str(preview_id)
    ensure_scope(db,mid,aid)
    try:
        row=correct_preview(db,merchant_id=mid,application_id=aid,preview_id=pid,
            expected_digest=data.expected_digest)
        result=summary(row)
        write_audit(db,actor_type="user",actor_id=str(user.id),merchant_id=mid,
            action="iveri.billing.correction_prepared",resource_type="iveri_billing_preview",
            resource_id=row.id,metadata={"supersedes_id":pid,"revision":row.revision,"posting_enabled":False})
        db.commit()
        return result
    except (ValueError,OverflowError):
        db.rollback()
        raise HTTPException(409,"Correction unavailable or quotation history conflicts") from None
