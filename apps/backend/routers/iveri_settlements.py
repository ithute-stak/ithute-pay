"""Offline settlement case API; no live evidence, settlement or ledger writes."""
from decimal import Decimal
from uuid import UUID
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from core.access_control import MerchantContext, merchant_context
from database.models import IVeriSettlementCase, User
from database.session import get_db
from services.collection_drafts import _scope
from services.audit import write_audit
from routers.collections import CollectionRoute
from routers.merchant_network_admin import _network_admin
from providers.iveri.reconciliation import CollectionRow
from providers.iveri.settlement_reconciliation import (BankSettlementFixture, assess_direct_settlement,
    parse_bank_settlement_csv, MAX_BANK_CSV_BYTES)
from providers.iveri.posting_rehearsal import prepare_fixture
from providers.iveri.custody_settlement import PayoutFixture, prepare_custody
from providers.iveri.settlement_cases import record_case, review_case, list_cases, case_payload

router=APIRouter(route_class=CollectionRoute,tags=["iVeri settlement rehearsals"])
MERCHANT="/payments/settlement-cases"
ADMIN="/admin/iveri/merchants/{merchant_id}/applications/{application_id}/settlement-cases"


def settlement_context(ctx: MerchantContext=Depends(merchant_context)):
    if (set(ctx.api_key.scopes or [])!={"payments:settlements:test"}
            or ctx.application.environment!="test" or not ctx.api_key.prefix.startswith("ipb_test_")):
        raise HTTPException(403,"Dedicated settlement reporting permission required")
    return ctx


def ensure_scope(db,merchant_id,application_id):
    if db.scalar(_scope(merchant_id,application_id)) is None:
        raise HTTPException(404,"Test application not found")


def owned(db,merchant_id,application_id,case_id):
    row=db.scalar(select(IVeriSettlementCase).where(IVeriSettlementCase.id==case_id,
        IVeriSettlementCase.application_id==application_id,
        IVeriSettlementCase.application_id.in_(_scope(merchant_id,application_id))))
    if row is None:
        raise HTTPException(404,"Settlement case not found")
    return row


class CollectionFixture(BaseModel):
    model_config=ConfigDict(extra="forbid")
    recon_reference: str=Field(pattern=r"^[0-9]{8}$")
    gross_minor: int=Field(strict=True,ge=1,le=9999999999)
    provider_cost_minor: int=Field(strict=True,ge=0,le=9999999999)


class DepositFixture(BaseModel):
    model_config=ConfigDict(extra="forbid")
    deposit_reference: str=Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")
    amount_minor: int=Field(strict=True,ge=1,le=9999999999)


class CaseScope(BaseModel):
    model_config=ConfigDict(extra="forbid")
    acquirer: str=Field(pattern=r"^[A-Za-z0-9_.-]{1,32}$")
    merchant_usn: str=Field(pattern=r"^[0-9]{5,20}$")
    cycle: str=Field(pattern=r"^[0-9]{5,8}$")
    expected: list[CollectionFixture]=Field(max_length=1000)
    reported: list[CollectionFixture]=Field(max_length=1000)
class CaseCreate(CaseScope):
    deposits: list[DepositFixture]=Field(max_length=1000)


class CaseCSVPreview(CaseScope):
    bank_csv: str=Field(min_length=1,max_length=MAX_BANK_CSV_BYTES,repr=False)


class SyntheticPayout(BaseModel):
    model_config=ConfigDict(extra="forbid")
    reference: str=Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")
    amount_minor: int=Field(strict=True,ge=1,le=9999999999)


class CaseCustodyPreview(CaseCSVPreview):
    settlement_model: Literal["payfac_custody"]
    payouts: list[SyntheticPayout]=Field(max_length=1000)


class CaseReview(BaseModel):
    model_config=ConfigDict(extra="forbid")
    version: int=Field(strict=True,ge=0)
    accept: bool=Field(strict=True)


@router.get(MERCHANT)
def merchant_list(limit: int=Query(50,ge=1,le=200),db: Session=Depends(get_db),
                  ctx: MerchantContext=Depends(settlement_context)):
    return list_cases(db,merchant_id=ctx.merchant.id,application_id=ctx.application.id,limit=limit)


@router.get(MERCHANT+"/{case_id}")
def merchant_detail(case_id: UUID,db: Session=Depends(get_db),ctx: MerchantContext=Depends(settlement_context)):
    return case_payload(owned(db,ctx.merchant.id,ctx.application.id,str(case_id)))


@router.get(ADMIN)
def admin_list(merchant_id: UUID,application_id: UUID,limit: int=Query(50,ge=1,le=200),
               db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    ensure_scope(db,str(merchant_id),str(application_id))
    return list_cases(db,merchant_id=str(merchant_id),application_id=str(application_id),limit=limit)


@router.post(ADMIN+"/csv-preview")
def csv_preview(merchant_id: UUID,application_id: UUID,data: CaseCSVPreview,
                db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    """Validate and compare an internal CSV fixture without creating a case or posting."""
    mid,aid=str(merchant_id),str(application_id)
    ensure_scope(db,mid,aid)
    terms=dict(merchant_id=mid,acquirer=data.acquirer,merchant_usn=data.merchant_usn,cycle=data.cycle)
    def rows(values):
        return tuple(CollectionRow(**terms,recon_reference=x.recon_reference,
            gross=Decimal(x.gross_minor)/100,provider_cost=Decimal(x.provider_cost_minor)/100) for x in values)
    try:
        deposits,fingerprint=parse_bank_settlement_csv(data.bank_csv,**terms)
        expected,reported=rows(data.expected),rows(data.reported)
        result=assess_direct_settlement(**terms,expected=expected,reported=reported,deposits=deposits)
        rehearsal=prepare_fixture(**terms,application_id=aid,expected=expected,reported=reported,deposits=deposits)
        payload={k+"_minor" if isinstance(v,Decimal) else k:
            int(v*100) if isinstance(v,Decimal) else v for k,v in result.items()}
        return {**payload,"schema_version":1,"format":"internal_normalized_csv",
            "deposit_count":len(deposits),"evidence_sha256":fingerprint,
            "bank_authenticated":False,"persisted":False,"posting_rehearsal":rehearsal}
    except ValueError:
        raise HTTPException(409,"Invalid or conflicting settlement CSV fixture") from None


@router.post(ADMIN+"/custody-preview")
def custody_preview(merchant_id: UUID,application_id: UUID,data: CaseCustodyPreview,
                    db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    """Explicit Model B rehearsal; no actual custody or payout authorization."""
    mid,aid=str(merchant_id),str(application_id)
    ensure_scope(db,mid,aid)
    terms=dict(merchant_id=mid,acquirer=data.acquirer,merchant_usn=data.merchant_usn,cycle=data.cycle)
    def rows(values):
        return tuple(CollectionRow(**terms,recon_reference=x.recon_reference,
            gross=Decimal(x.gross_minor)/100,provider_cost=Decimal(x.provider_cost_minor)/100) for x in values)
    try:
        deposits,_=parse_bank_settlement_csv(data.bank_csv,**terms)
        return prepare_custody(**terms,application_id=aid,expected=rows(data.expected),
            reported=rows(data.reported),deposits=deposits,
            payouts=tuple(PayoutFixture(x.reference,x.amount_minor) for x in data.payouts))
    except ValueError:
        raise HTTPException(409,"Invalid or conflicting custody settlement fixture") from None
    finally:
        db.rollback()


@router.post(ADMIN)
def submit(merchant_id: UUID,application_id: UUID,data: CaseCreate,
           db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    mid,aid=str(merchant_id),str(application_id)
    ensure_scope(db,mid,aid)
    terms=dict(merchant_id=mid,acquirer=data.acquirer,merchant_usn=data.merchant_usn,cycle=data.cycle)
    def rows(values):
        return tuple(CollectionRow(**terms,recon_reference=x.recon_reference,
            gross=Decimal(x.gross_minor)/100,provider_cost=Decimal(x.provider_cost_minor)/100) for x in values)
    try:
        row=record_case(db,**terms,application_id=aid,submitted_by=str(user.id),
            expected=rows(data.expected),reported=rows(data.reported),
            deposits=tuple(BankSettlementFixture(**terms,deposit_reference=x.deposit_reference,
                amount=Decimal(x.amount_minor)/100) for x in data.deposits))
        write_audit(db,actor_type="user",actor_id=str(user.id),merchant_id=mid,
            action="iveri.settlement.evidence_submitted",resource_type="iveri_settlement_case",
            resource_id=row.id,metadata={"source":"offline_fixture","posting_enabled":False})
        result=case_payload(row)
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409,"Invalid or conflicting settlement fixture") from None


@router.post(ADMIN+"/{case_id}/review")
def review(merchant_id: UUID,application_id: UUID,case_id: UUID,data: CaseReview,
           db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    mid,aid,cid=str(merchant_id),str(application_id),str(case_id)
    owned(db,mid,aid,cid)
    try:
        row=review_case(db,merchant_id=mid,application_id=aid,case_id=cid,
            reviewed_by=str(user.id),expected_version=data.version,accept=data.accept)
        write_audit(db,actor_type="user",actor_id=str(user.id),merchant_id=mid,
            action="iveri.settlement.evidence_reviewed",resource_type="iveri_settlement_case",
            resource_id=cid,metadata={"state":row.state,"posting_enabled":False})
        result=case_payload(row)
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409,"Independent review of open evidence required") from None
