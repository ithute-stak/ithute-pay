"""Platform-controlled master merchant onboarding and commercial agreements.

No money-moving routes use these records yet. Shared custody is blocked.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.access_control import get_current_active_user
from database.models import (
    Application, Merchant, MerchantCommercialAgreement, PlatformMerchantSettings, ProviderConfiguration,
    TenantMerchantContract, TenantProviderAccount, User,
)
from database.session import get_db
from services.audit import write_audit
from services.crypto_service import encrypt_local_secret
from integrations.mpesa.contracts import MPESA_CAPABILITY_KEYS
from services.mpesa_direct_b2b_preview import preview_direct_b2b
from services.mpesa_direct_commission import commission_quote, reconcile_collections
from services import mpesa_direct_disbursement as disbursements
from services.mpesa_company_reconciliation import report as company_reconciliation_report
from services.mpesa_direct_b2b_requests import create_request, list_requests, review_request, serialize_request
from services.mpesa_pass_through_lifecycle import TransactionError

router = APIRouter(prefix="/admin/merchant-network", tags=["Merchant Network Administration"])


def _network_admin(user: User = Depends(get_current_active_user)) -> User:
    # Commercial approval and merchant hierarchy must not be available to
    # operations, finance, developer or support roles.
    if str(user.role) not in {"platform_super_admin", "platform_admin"}:
        raise HTTPException(status_code=403, detail="Merchant-network administrator required")
    return user


class MasterRegistration(BaseModel):
    merchant_id: str = Field(min_length=36, max_length=36)


class TenantEnrollment(BaseModel):
    merchant_id: str = Field(min_length=36, max_length=36)
    custody_mode: str = Field(default="own_shortcode", pattern="^(own_shortcode|master_shortcode)$")


class TenantReview(BaseModel):
    approve: bool
    kyc_verified: bool = False
    evidence_reference: str = Field(min_length=8, max_length=180)


class AgreementProposal(BaseModel):
    version: int = Field(ge=1)
    currency: str = Field(default="LSL", pattern="^LSL$")
    inbound_fixed_fee: Decimal = Field(default=Decimal("0.00"), ge=0)
    inbound_percentage_fee: Decimal = Field(default=Decimal("1.00"), ge=0, le=100)
    outbound_fixed_fee: Decimal = Field(default=Decimal("0.00"), ge=0)
    outbound_percentage_fee: Decimal = Field(default=Decimal("2.00"), ge=0, le=100)
    provider_cost_payer: str = Field(default="tenant", pattern="^(tenant|ithute)$")


def _master(db: Session) -> PlatformMerchantSettings:
    row = db.scalar(select(PlatformMerchantSettings).where(
        PlatformMerchantSettings.active.is_(True),
    ))
    if row is None:
        raise HTTPException(status_code=409, detail="Ithute master merchant is not configured")
    return row


def _tenant(db: Session, merchant_id: str) -> TenantMerchantContract:
    row = db.scalar(select(TenantMerchantContract).where(
        TenantMerchantContract.tenant_merchant_id == merchant_id,
    ).with_for_update())
    if row is None:
        raise HTTPException(status_code=404, detail="Tenant contract not found")
    return row


def _contract_data(contract: TenantMerchantContract) -> dict:
    return {
        "id": contract.id,
        "master_merchant_id": contract.master_merchant_id,
        "tenant_merchant_id": contract.tenant_merchant_id,
        "custody_mode": contract.custody_mode,
        "status": contract.status,
        "kyc_status": contract.kyc_status,
    }


@router.post("/master", status_code=201)
def register_master(
    payload: MasterRegistration,
    db: Session = Depends(get_db), user: User = Depends(_network_admin),
):
    # Bootstrap is deliberately one-shot. Do not let an API rotate the platform
    # master without a formal migration/approval process.
    if db.scalar(select(PlatformMerchantSettings.id)):
        raise HTTPException(status_code=409, detail="Master merchant already registered")
    merchant = db.get(Merchant, payload.merchant_id)
    if not merchant or merchant.status != "active":
        raise HTTPException(status_code=404, detail="Active master merchant not found")
    row = PlatformMerchantSettings(
        merchant_id=merchant.id, active=True, shared_custody_enabled=False,
    )
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Master merchant already registered") from None
    write_audit(
        db, actor_type="user", actor_id=user.id, action="master_merchant.registered",
        resource_type="platform_merchant_settings", resource_id=row.id,
        merchant_id=merchant.id,
    )
    db.commit()
    return {"merchant_id": merchant.id, "active": True, "shared_custody_enabled": False}


@router.get("/master")
def get_master(
    db: Session = Depends(get_db), _: User = Depends(_network_admin),
):
    row = _master(db)
    return {
        "merchant_id": row.merchant_id,
        "active": row.active,
        "shared_custody_enabled": row.shared_custody_enabled,
    }


@router.post("/tenants", status_code=201)
def enroll_tenant(
    payload: TenantEnrollment,
    db: Session = Depends(get_db), user: User = Depends(_network_admin),
):
    master = _master(db)
    merchant = db.get(Merchant, payload.merchant_id)
    if not merchant or merchant.status != "active":
        raise HTTPException(status_code=404, detail="Active tenant merchant not found")
    if merchant.id == master.merchant_id:
        raise HTTPException(status_code=409, detail="Master cannot enroll itself")
    if db.scalar(select(TenantMerchantContract.id).where(
        TenantMerchantContract.tenant_merchant_id == merchant.id,
    )):
        raise HTTPException(status_code=409, detail="Tenant already enrolled")
    # Master-shortcode tenancy can be requested but NEVER approved here.
    row = TenantMerchantContract(
        master_merchant_id=master.merchant_id,
        tenant_merchant_id=merchant.id,
        custody_mode=payload.custody_mode,
        status="pending", kyc_status="pending", requested_by=str(user.id),
    )
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Tenant already enrolled") from None
    write_audit(
        db, actor_type="user", actor_id=user.id, action="tenant_merchant.enrolled",
        resource_type="tenant_merchant_contract", resource_id=row.id,
        merchant_id=merchant.id, metadata={"custody_mode": row.custody_mode},
    )
    db.commit()
    return _contract_data(row)


@router.get("/tenants")
def list_tenants(
    db: Session = Depends(get_db), _: User = Depends(_network_admin),
):
    master = _master(db)
    rows = db.scalars(select(TenantMerchantContract).where(
        TenantMerchantContract.master_merchant_id == master.merchant_id,
    ).order_by(TenantMerchantContract.created_at.desc())).all()
    return [_contract_data(row) for row in rows]


@router.post("/tenants/{merchant_id}/review")
def review_tenant(
    merchant_id: str, payload: TenantReview,
    db: Session = Depends(get_db), user: User = Depends(_network_admin),
):
    row = _tenant(db, merchant_id)
    master = _master(db)
    if row.master_merchant_id != master.merchant_id or row.status != "pending":
        raise HTTPException(status_code=409, detail="Tenant is not pending review")
    if payload.approve:
        if row.custody_mode != "own_shortcode":
            raise HTTPException(
                status_code=409,
                detail="Master-shortcode custody requires separate provider and regulatory authorization",
            )
        if not payload.kyc_verified:
            raise HTTPException(status_code=409, detail="KYC verification required")
        if row.requested_by == str(user.id):
            raise HTTPException(status_code=409, detail="Different approver required")
        row.status, row.kyc_status = "approved", "verified"
        row.approved_by = str(user.id)
    else:
        row.status, row.kyc_status = "rejected", "rejected"
    write_audit(
        db, actor_type="user", actor_id=user.id, action="tenant_merchant.reviewed",
        resource_type="tenant_merchant_contract", resource_id=row.id,
        merchant_id=row.tenant_merchant_id,
        metadata={"status": row.status, "evidence_reference": payload.evidence_reference},
    )
    db.commit()
    return _contract_data(row)


@router.post("/tenants/{merchant_id}/suspend")
def suspend_tenant(
    merchant_id: str,
    db: Session = Depends(get_db), user: User = Depends(_network_admin),
):
    row = _tenant(db, merchant_id)
    if row.status != "approved":
        raise HTTPException(status_code=409, detail="Only approved tenants may be suspended")
    row.status = "suspended"
    # These flags are not yet live routing gates; future payment routing
    # must check contract status on EVERY operation.
    db.execute(
        TenantProviderAccount.__table__.update()
        .where(TenantProviderAccount.merchant_id == merchant_id)
        .values(enabled=False)
    )
    write_audit(
        db, actor_type="user", actor_id=user.id, action="tenant_merchant.suspended",
        resource_type="tenant_merchant_contract", resource_id=row.id,
        merchant_id=merchant_id,
    )
    db.commit()
    return _contract_data(row)


@router.post("/tenants/{merchant_id}/agreements", status_code=201)
def propose_agreement(
    merchant_id: str, payload: AgreementProposal,
    db: Session = Depends(get_db), user: User = Depends(_network_admin),
):
    row = _tenant(db, merchant_id)
    if row.status not in {"pending", "approved"}:
        raise HTTPException(status_code=409, detail="Tenant is not eligible")
    agreement = MerchantCommercialAgreement(
        merchant_id=merchant_id, version=payload.version, currency=payload.currency,
        inbound_fixed_fee=payload.inbound_fixed_fee,
        inbound_percentage_fee=payload.inbound_percentage_fee,
        outbound_fixed_fee=payload.outbound_fixed_fee,
        outbound_percentage_fee=payload.outbound_percentage_fee,
        provider_cost_payer=payload.provider_cost_payer,
        proposed_by=str(user.id), status="draft",
    )
    db.add(agreement)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Agreement version already exists") from None
    write_audit(
        db, actor_type="user", actor_id=user.id, action="merchant_agreement.proposed",
        resource_type="merchant_commercial_agreement", resource_id=agreement.id,
        merchant_id=merchant_id, metadata={"version": agreement.version},
    )
    db.commit()
    return {"id": agreement.id, "version": agreement.version, "status": agreement.status}


@router.get("/agreements")
def list_agreements(
    db: Session = Depends(get_db), _: User = Depends(_network_admin),
):
    master = _master(db)
    tenant_ids = select(TenantMerchantContract.tenant_merchant_id).where(
        TenantMerchantContract.master_merchant_id == master.merchant_id,
    )
    rows = db.scalars(select(MerchantCommercialAgreement).where(
        MerchantCommercialAgreement.merchant_id.in_(tenant_ids),
    ).order_by(
        MerchantCommercialAgreement.created_at.desc(),
    )).all()
    return [{
        "id": row.id, "merchant_id": row.merchant_id,
        "version": row.version, "status": row.status, "currency": row.currency,
        "inbound_fixed_fee": str(row.inbound_fixed_fee),
        "inbound_percentage_fee": str(row.inbound_percentage_fee),
        "outbound_fixed_fee": str(row.outbound_fixed_fee),
        "outbound_percentage_fee": str(row.outbound_percentage_fee),
        "provider_cost_payer": row.provider_cost_payer,
        "proposed_by": row.proposed_by,
        "approved_by": row.approved_by,
    } for row in rows]


@router.post("/agreements/{agreement_id}/approve")
def approve_agreement(
    agreement_id: str,
    db: Session = Depends(get_db), user: User = Depends(_network_admin),
):
    agreement = db.scalar(select(MerchantCommercialAgreement).where(
        MerchantCommercialAgreement.id == agreement_id,
    ).with_for_update())
    if agreement is None:
        raise HTTPException(status_code=404, detail="Agreement not found")
    tenant = _tenant(db, agreement.merchant_id)
    if tenant.status != "approved" or tenant.custody_mode != "own_shortcode":
        raise HTTPException(status_code=409, detail="Only approved own-shortcode tenants are eligible")
    if agreement.status != "draft":
        raise HTTPException(status_code=409, detail="Agreement is not a draft")
    if agreement.proposed_by == str(user.id):
        raise HTTPException(status_code=409, detail="Different approver required")
    if db.scalar(select(MerchantCommercialAgreement.id).where(
        MerchantCommercialAgreement.merchant_id == agreement.merchant_id,
        MerchantCommercialAgreement.status == "approved",
    )):
        raise HTTPException(status_code=409, detail="Retire current agreement before approval")
    agreement.status = "approved"
    agreement.approved_by = str(user.id)
    agreement.approved_at = datetime.now(timezone.utc)
    agreement.effective_at = agreement.approved_at
    write_audit(
        db, actor_type="user", actor_id=user.id, action="merchant_agreement.approved",
        resource_type="merchant_commercial_agreement", resource_id=agreement.id,
        merchant_id=agreement.merchant_id,
        metadata={"version": agreement.version},
    )
    db.commit()
    return {"id": agreement.id, "version": agreement.version, "status": agreement.status}


# Independent merchant configuration is staged only. Existing active profiles
# and the master's gateway are deliberately not editable through these routes.
MPESA_DRAFT_SOURCE = "independent-merchant-draft"


class MpesaCompanyProfileDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shortcode: str = Field(pattern=r"^[0-9]{4,12}$")
    origin: str = Field(min_length=1, max_length=255)
    api_key: SecretStr | None = None
    public_key: SecretStr | None = None
    requested_capabilities: list[str] = Field(default_factory=list, max_length=7)


def _company_application(db: Session, merchant_id: str, application_id: str, *, lock: bool = False):
    master = _master(db)
    merchant = db.get(Merchant, merchant_id)
    if merchant is None or merchant.status != "active" or merchant.id == master.merchant_id:
        raise HTTPException(status_code=404, detail="Active company merchant not found")
    contract = db.scalar(select(TenantMerchantContract).where(
        TenantMerchantContract.tenant_merchant_id == merchant_id,
        TenantMerchantContract.master_merchant_id == master.merchant_id,
        TenantMerchantContract.custody_mode == "own_shortcode",
        TenantMerchantContract.status.in_(("pending", "approved")),
    ))
    if contract is None:
        raise HTTPException(status_code=409, detail="Own-shortcode company enrollment required")
    query = select(Application).where(Application.id == application_id, Application.merchant_id == merchant_id)
    app = db.scalar(query.with_for_update() if lock else query)
    if app is None or app.status != "active":
        raise HTTPException(status_code=404, detail="Active company application not found")
    if app.environment not in {"test", "live"}:
        raise HTTPException(status_code=409, detail="Unsupported application environment")
    return app, "sandbox" if app.environment == "test" else "production"


def _mpesa_profile(db: Session, app: Application, environment: str, *, lock: bool = False):
    scope = select(ProviderConfiguration).where(
        ProviderConfiguration.merchant_id == app.merchant_id,
        ProviderConfiguration.provider == "mpesa",
    )
    exact = scope.where(ProviderConfiguration.application_id == app.id)
    row = db.scalar(exact.with_for_update() if lock else exact)
    inherited = db.scalars(scope.where(
        ProviderConfiguration.application_id.is_(None),
        ProviderConfiguration.environment == environment,
        ProviderConfiguration.enabled.is_(True),
    )).first()
    editable = inherited is None and (row is None or (
        not row.enabled and row.mode == "disabled" and row.environment == environment
        and (row.metadata_json or {}).get("source") == MPESA_DRAFT_SOURCE
    ))
    return row, editable


def _mpesa_profile_data(app, environment, row, editable):
    return {
        "merchant_id": app.merchant_id, "application_id": app.id,
        "environment": environment, "market": "vodacomLES", "country": "LES", "currency": "LSL",
        "shortcode": row.service_provider_code if row else None,
        "origin": row.origin if row else None,
        "has_api_key": bool(row and row.api_key_ciphertext),
        "has_public_key": bool(row and row.public_key),
        "requested_capabilities": (row.metadata_json or {}).get("requested_capabilities", []) if row else [],
        "status": "draft" if row and editable else "existing_profile" if not editable else "not_configured",
        "editable": editable, "live_execution_authorized": False,
    }


@router.get("/tenants/{merchant_id}/mpesa-profiles/{application_id}")
def get_company_mpesa_profile(merchant_id: str, application_id: str,
                              db: Session = Depends(get_db), _: User = Depends(_network_admin)):
    app, environment = _company_application(db, merchant_id, application_id)
    row, editable = _mpesa_profile(db, app, environment)
    return _mpesa_profile_data(app, environment, row, editable)


@router.put("/tenants/{merchant_id}/mpesa-profiles/{application_id}")
def save_company_mpesa_profile(merchant_id: str, application_id: str, payload: dict,
                               db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    # Validation errors must not echo any submitted key material.
    try:
        draft = MpesaCompanyProfileDraft.model_validate(payload)
    except ValidationError:
        raise HTTPException(status_code=422, detail="Invalid M-PESA profile fields") from None
    if any(key not in MPESA_CAPABILITY_KEYS for key in draft.requested_capabilities):
        raise HTTPException(status_code=422, detail="Unknown M-PESA product")
    origin = draft.origin.strip()
    if not origin or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in origin):
        raise HTTPException(status_code=422, detail="Invalid registered Origin")
    app, environment = _company_application(db, merchant_id, application_id, lock=True)
    if environment == "production" and (origin == "*" or set(draft.shortcode) == {"0"}):
        raise HTTPException(status_code=422, detail="Production requires registered Origin and organisation shortcode")
    row, editable = _mpesa_profile(db, app, environment, lock=True)
    if not editable:
        raise HTTPException(status_code=409, detail="Existing merchant profile is not editable through draft configuration")
    owner = db.scalar(select(TenantProviderAccount).where(
        TenantProviderAccount.provider == "mpesa",
        TenantProviderAccount.environment == environment,
        TenantProviderAccount.shortcode == draft.shortcode,
    ))
    if owner and owner.merchant_id != merchant_id:
        raise HTTPException(status_code=409, detail="Shortcode belongs to another merchant")
    api_key = draft.api_key.get_secret_value().strip() if draft.api_key else ""
    public_key = draft.public_key.get_secret_value().strip() if draft.public_key else ""
    if len(api_key) > 4096 or len(public_key) > 16384:
        raise HTTPException(status_code=422, detail="Invalid credential length")
    if not row:
        row = ProviderConfiguration(merchant_id=merchant_id, application_id=app.id, provider="mpesa")
    elif row.service_provider_code != draft.shortcode and (row.api_key_ciphertext or row.public_key):
        if not api_key or not public_key:
            raise HTTPException(status_code=409, detail="Changing shortcode requires both new credentials")
    row.environment, row.mode, row.enabled = environment, "disabled", False
    row.market, row.country, row.currency = "vodacomLES", "LES", "LSL"
    row.service_provider_code, row.origin = draft.shortcode, origin
    if api_key:
        row.api_key_ciphertext = encrypt_local_secret(api_key)
    if public_key:
        row.public_key = public_key
    row.metadata_json = {
        "source": MPESA_DRAFT_SOURCE,
        "requested_capabilities": sorted(set(draft.requested_capabilities)),
        "capabilities": {key: False for key in MPESA_CAPABILITY_KEYS},
    }
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Conflicting merchant profile; refresh and retry") from None
    write_audit(db, actor_type="user", actor_id=user.id, action="mpesa_company_profile.draft_saved",
                resource_type="provider_configuration", resource_id=row.id, merchant_id=merchant_id,
                metadata={"application_id": app.id, "environment": environment, "requested_capabilities": sorted(set(draft.requested_capabilities))})
    db.commit()
    return _mpesa_profile_data(app, environment, row, True)


class DirectB2BPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    direction: Literal["company_to_master", "master_to_company"]
    purpose: Literal["commission_payment", "funding_transfer"]
    amount_minor: int = Field(strict=True, ge=1, le=100_000_000_000)


@router.post("/tenants/{merchant_id}/mpesa-profiles/{application_id}/b2b-preview")
def company_b2b_preview(merchant_id: str, application_id: str, payload: DirectB2BPreviewRequest,
                        db: Session = Depends(get_db), _: User = Depends(_network_admin)):
    _company_application(db, merchant_id, application_id)
    try:
        return preview_direct_b2b(db, company_id=merchant_id, application_id=application_id,
                                  direction=payload.direction, purpose=payload.purpose,
                                  amount_minor=payload.amount_minor)
    except TransactionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


class DirectB2BRequestCreate(DirectB2BPreviewRequest):
    source_reference: str = Field(min_length=1, max_length=100)
    idempotency_key: str = Field(min_length=8, max_length=80)


class DirectB2BRequestReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approve: bool = Field(strict=True)
    evidence_reference: str = Field(min_length=1, max_length=100)


@router.post("/tenants/{merchant_id}/mpesa-profiles/{application_id}/b2b-requests", status_code=201)
def create_company_b2b_request(merchant_id: str, application_id: str, payload: DirectB2BRequestCreate,
                               db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    _company_application(db, merchant_id, application_id)
    try:
        row = create_request(db, company_id=merchant_id, application_id=application_id,
                             actor_id=str(user.id), **payload.model_dump())
        db.commit()
        return serialize_request(row)
    except TransactionError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Conflicting B2B reference; refresh and retry with the original key") from None


@router.get("/tenants/{merchant_id}/mpesa-profiles/{application_id}/b2b-requests")
def list_company_b2b_requests(merchant_id: str, application_id: str,
                              db: Session = Depends(get_db), _: User = Depends(_network_admin)):
    try:
        return [serialize_request(row) for row in list_requests(db, company_id=merchant_id, application_id=application_id)]
    except TransactionError:
        raise HTTPException(status_code=404, detail="Company application not found") from None


@router.post("/tenants/{merchant_id}/mpesa-profiles/{application_id}/b2b-requests/{request_id}/review")
def review_company_b2b_request(merchant_id: str, application_id: str, request_id: str, payload: DirectB2BRequestReview,
                               db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    try:
        row = review_request(db, company_id=merchant_id, application_id=application_id, request_id=request_id,
                             actor_id=str(user.id), **payload.model_dump())
        if row is None:
            raise HTTPException(status_code=404, detail="B2B request not found")
        db.commit()
        return serialize_request(row)
    except TransactionError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from None


class DirectCommissionQuote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    direction: Literal["incoming", "outgoing"]
    amount_minor: int = Field(strict=True, ge=1, le=100_000_000_000)


@router.post("/tenants/{merchant_id}/mpesa-profiles/{application_id}/commission-quote")
def company_commission_quote(merchant_id: str, application_id: str, payload: DirectCommissionQuote,
                             db: Session = Depends(get_db), _: User = Depends(_network_admin)):
    _company_application(db, merchant_id, application_id)
    try:
        return commission_quote(db, merchant_id, payload.direction, payload.amount_minor)
    except TransactionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@router.get("/tenants/{merchant_id}/mpesa-profiles/{application_id}/commission-reconciliation")
def company_commission_reconciliation(merchant_id: str, application_id: str, start_date: date, end_date: date,
                                      db: Session = Depends(get_db), _: User = Depends(_network_admin)):
    _company_application(db, merchant_id, application_id)
    try:
        return reconcile_collections(db, merchant_id, application_id, start_date, end_date)
    except TransactionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


class DirectDisbursementPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount_minor: int = Field(strict=True, ge=1, le=100_000_000_000)
    source_reference: str = Field(min_length=1, max_length=100)
    beneficiary_reference: str = Field(min_length=1, max_length=100)


class DirectDisbursementCreate(DirectDisbursementPreview):
    idempotency_key: str = Field(min_length=8, max_length=80)


@router.post("/tenants/{merchant_id}/mpesa-profiles/{application_id}/disbursement-preview")
def preview_company_disbursement(merchant_id: str, application_id: str, payload: DirectDisbursementPreview,
                                 db: Session = Depends(get_db), _: User = Depends(_network_admin)):
    _company_application(db, merchant_id, application_id)
    try:
        return disbursements.preview(db, company_id=merchant_id, application_id=application_id, **payload.model_dump())
    except TransactionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@router.post("/tenants/{merchant_id}/mpesa-profiles/{application_id}/disbursement-plans", status_code=201)
def create_company_disbursement(merchant_id: str, application_id: str, payload: DirectDisbursementCreate,
                                db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    _company_application(db, merchant_id, application_id)
    try:
        row = disbursements.create(db, company_id=merchant_id, application_id=application_id,
                                   actor_id=str(user.id), **payload.model_dump())
        db.commit()
        return disbursements.serialize(row)
    except TransactionError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Conflicting disbursement reference; retry with original key") from None


@router.get("/tenants/{merchant_id}/mpesa-profiles/{application_id}/disbursement-plans")
def list_company_disbursements(merchant_id: str, application_id: str,
                               db: Session = Depends(get_db), _: User = Depends(_network_admin)):
    try:
        return [disbursements.serialize(row) for row in disbursements.list_plans(
            db, company_id=merchant_id, application_id=application_id)]
    except TransactionError:
        raise HTTPException(status_code=404, detail="Company application not found") from None


@router.post("/tenants/{merchant_id}/mpesa-profiles/{application_id}/disbursement-plans/{plan_id}/review")
def review_company_disbursement(merchant_id: str, application_id: str, plan_id: str, payload: DirectB2BRequestReview,
                                db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    try:
        row = disbursements.review(db, company_id=merchant_id, application_id=application_id,
                                   plan_id=plan_id, actor_id=str(user.id), **payload.model_dump())
        if row is None:
            raise HTTPException(status_code=404, detail="Disbursement plan not found")
        db.commit()
        return disbursements.serialize(row)
    except TransactionError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from None


@router.get("/tenants/{merchant_id}/mpesa-profiles/{application_id}/reconciliation-monitor")
def company_reconciliation_monitor(merchant_id: str, application_id: str, start_date: date, end_date: date,
                                   db: Session = Depends(get_db), _: User = Depends(_network_admin)):
    _company_application(db, merchant_id, application_id)
    try:
        return company_reconciliation_report(db, merchant_id=merchant_id, application_id=application_id,
                                             start_date=start_date, end_date=end_date)
    except TransactionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
