"""Sandbox PayFac administration and scoped developer rehearsals; no money movement."""
from typing import Annotated, Literal
from uuid import UUID
from functools import wraps
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from database.base import utcnow
from database.models import User
from database.models.iveri_payfac import IVeriPayfacProfile, IVeriPayfacProfileHistory, IVeriPayfacRecurringMapping, IVeriPayfacRecurringMappingHistory, IVeriPayfacCommissionDestination
from database.session import get_db
from providers.iveri.contracts import test_envelope
from providers.iveri.payfac import attach_submerchant, FIELDS
from services import payfac_routing as routing, payfac_events, payfac_developer_credentials
from core.access_control import MerchantContext, merchant_context
from routers.collections import CollectionRoute
from routers.merchant_network_admin import _network_admin
from services.audit import write_audit

router = APIRouter(route_class=CollectionRoute, tags=["iVeri PayFac rehearsals"])
PATH = "/admin/iveri/payfac/merchants/{merchant_id}/applications/{application_id}"
Label = Annotated[str, Field(min_length=1, max_length=64)]


class ProfileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    master_application_id: UUID
    sub_id: str = Field(pattern=r"^TEST-[A-Z0-9_-]{1,59}$")
    name: Label
    city: Label
    region: Label
    postal_code: Label
    address: Label
    category_code: str = Field(pattern=r"^[0-9]{4}$")
    settlement_reference: UUID
    funding_reference: UUID


def _http_route(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except routing.PayfacRouteError as exc:
            raise HTTPException(exc.status_code, str(exc)) from None
    return wrapped


_application = _http_route(routing._application)
_master = _http_route(routing._master)
_fixture = routing._fixture
_owned = _http_route(routing._owned)
_validate_mapping = _http_route(routing._validate_mapping)
_owned_mapping = _http_route(routing._owned_mapping)
_resolve_recurring_route = _http_route(routing.resolve_recurring_route)


def _summary(row):
    return dict(application_id=row.application_id, master_application_id=row.master_application_id,
        master_profile_version=row.master_profile_version, sub_id=row.sub_id, state=row.state,
        name=row.name, city=row.city, region=row.region, postal_code=row.postal_code,
        address=row.address, category_code=row.category_code,
        settlement_reference=row.settlement_reference, funding_reference=row.funding_reference,
        settlement_model="provider_direct", source="sandbox_rehearsal",
        bank_accounts_verified=False, provider_certified=False, dispatch_enabled=False,
        posting_enabled=False, execution_authorized=False, live_enabled=False)


def _response(data, status=200):
    return JSONResponse(data, status_code=status, headers={"Cache-Control":"no-store"})


def _audit(db, user, merchant_id, row, action):
    write_audit(db, actor_type="user", actor_id=str(user.id), merchant_id=merchant_id,
        action="iveri.payfac." + action, resource_type="iveri_payfac_profile",
        resource_id=row.application_id, metadata={"state":row.state,"master_profile_version":row.master_profile_version,"execution_authorized":False})


@router.get(PATH)
def retrieve(merchant_id: UUID, application_id: UUID, db: Session = Depends(get_db),
             user: User = Depends(_network_admin)):
    _, row = _owned(db, str(merchant_id), str(application_id))
    return _response(_summary(row))


@router.post(PATH, status_code=201)
def propose(merchant_id: UUID, application_id: UUID, data: ProfileInput,
            db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    mid, aid = str(merchant_id), str(application_id)
    app = _application(db, mid, aid)
    master, config = _master(db, str(data.master_application_id), app)
    refs = [str(data.settlement_reference), str(data.funding_reference)]
    if not data.settlement_reference.int or not data.funding_reference.int or refs[0] == refs[1]:
        raise HTTPException(422, "Distinct nonzero synthetic account references required")
    if db.get(IVeriPayfacProfile, aid) or db.scalar(select(IVeriPayfacProfile).where(or_(
        IVeriPayfacProfile.sub_id == data.sub_id,
        IVeriPayfacProfile.settlement_reference.in_(refs),
        IVeriPayfacProfile.funding_reference.in_(refs)))):
        raise HTTPException(409, "Existing or conflicting PayFac profile")
    if db.scalar(select(IVeriPayfacProfile.application_id).where(
            IVeriPayfacProfile.master_application_id != str(data.master_application_id)).limit(1)):
        raise HTTPException(409, "One master sandbox application is supported")
    destination = db.scalar(select(IVeriPayfacCommissionDestination).limit(1))
    if destination is not None and (destination.master_application_id != str(data.master_application_id)
            or destination.account_reference in refs):
        raise HTTPException(409, "Conflicting master commission destination")
    from services.payfac_disbursement import require_unused_company_references
    try:
        require_unused_company_references(db, refs)
    except ValueError:
        raise HTTPException(409, "Synthetic account reference already reserved") from None
    fields = data.model_dump(mode="json")
    row = IVeriPayfacProfile(application_id=aid, master_profile_version=master.version,
        state="pending", proposed_by=str(user.id), **fields)
    try:
        _fixture(row, mid, config)
    except ValueError:
        raise HTTPException(422, "Invalid submerchant metadata") from None
    try:
        db.add(row)
        db.flush()
        _audit(db, user, mid, row, "proposed")
        result = _summary(row)
        db.commit()
        return _response(result, 201)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Conflicting PayFac profile") from None


class ProfileRenewalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_previous_version: int = Field(gt=0, strict=True)
    expected_master_profile_version: int = Field(gt=0, strict=True)


class ProfileReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_master_profile_version: int = Field(gt=0, strict=True)


@router.post(PATH + "/renew", status_code=201)
def renew_profile(merchant_id: UUID, application_id: UUID, data: ProfileRenewalInput,
                  db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    """Restage the same company identity on a newer version of its initial master role."""
    mid, aid = str(merchant_id), str(application_id)
    app, row = _owned(db, mid, aid)
    master, config = _master(db, row.master_application_id, app)
    old_version, new_version = row.master_profile_version, data.expected_master_profile_version
    if (row.state not in ("pending", "reviewed") or old_version != data.expected_previous_version
            or new_version <= old_version or master.version != new_version):
        raise HTTPException(409, "Non-suspended company and newer current master version required")
    try:
        _fixture(row, mid, config)
    except ValueError:
        raise HTTPException(409, "Invalid synthetic company metadata") from None
    history = IVeriPayfacProfileHistory(
        application_id=aid, master_application_id=row.master_application_id,
        master_profile_version=old_version, replacement_profile_version=new_version,
        sub_id=row.sub_id, name=row.name, city=row.city, region=row.region,
        postal_code=row.postal_code, address=row.address, category_code=row.category_code,
        settlement_reference=row.settlement_reference, funding_reference=row.funding_reference,
        state=row.state, proposed_by=row.proposed_by, reviewed_by=row.reviewed_by,
        superseded_by=str(user.id), original_created_at=row.created_at, original_updated_at=row.updated_at)
    try:
        db.add(history)
        row.master_profile_version = new_version
        row.state, row.proposed_by, row.reviewed_by = "pending", str(user.id), None
        row.created_at = utcnow()
        db.flush()
        _audit(db, user, mid, row, "profile_renewed")
        result = _summary(row)
        db.commit()
        return _response(result, 201)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Conflicting company profile renewal") from None


@router.get(PATH + "/history")
def profile_history(merchant_id: UUID, application_id: UUID,
                    before_version: int | None = Query(default=None, gt=0),
                    limit: int = Query(default=50, ge=1, le=100),
                    db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    _, profile = _owned(db, str(merchant_id), str(application_id))
    query = select(IVeriPayfacProfileHistory).where(
        IVeriPayfacProfileHistory.application_id == profile.application_id)
    if before_version is not None:
        query = query.where(IVeriPayfacProfileHistory.master_profile_version < before_version)
    rows = db.scalars(query.order_by(IVeriPayfacProfileHistory.master_profile_version.desc()).limit(limit + 1)).all()
    return _response({"application_id": profile.application_id, "source": "sandbox_rehearsal",
        "history": [{**_summary(row), "replacement_profile_version": row.replacement_profile_version,
            "proposed_by": row.proposed_by, "reviewed_by": row.reviewed_by, "superseded_by": row.superseded_by,
            "original_created_at": row.original_created_at.isoformat(),
            "original_updated_at": row.original_updated_at.isoformat()} for row in rows[:limit]],
        "next_before_version": rows[limit - 1].master_profile_version if len(rows) > limit else None,
        "execution_authorized": False, "dispatch_enabled": False, "posting_enabled": False,
        "live_enabled": False})


@router.post(PATH + "/review")
def review(merchant_id: UUID, application_id: UUID, data: ProfileReviewInput | None = None,
           db: Session = Depends(get_db),
           user: User = Depends(_network_admin)):
    mid, aid = str(merchant_id), str(application_id)
    app, row = _owned(db, mid, aid)
    master, _ = _master(db, row.master_application_id, app)
    renewed = db.scalar(select(IVeriPayfacProfileHistory.application_id).where(
        IVeriPayfacProfileHistory.application_id == aid).limit(1))
    if ((data is None and renewed is not None) or
            (data is not None and data.expected_master_profile_version != row.master_profile_version)):
        raise HTTPException(409, "Explicit current master version required for renewal review")
    if row.state != "pending" or row.proposed_by == str(user.id) or row.master_profile_version != master.version:
        raise HTTPException(409, "Independent review of current master version required")
    row.state, row.reviewed_by = "reviewed", str(user.id)
    _audit(db, user, mid, row, "reviewed")
    result = _summary(row)
    db.commit()
    return _response(result)


@router.post(PATH + "/suspend")
def suspend(merchant_id: UUID, application_id: UUID, db: Session = Depends(get_db),
            user: User = Depends(_network_admin)):
    mid, aid = str(merchant_id), str(application_id)
    _, row = _owned(db, mid, aid)
    if row.state != "reviewed":
        raise HTTPException(409, "Reviewed profile required")
    row.state = "suspended"
    _audit(db, user, mid, row, "suspended")
    result = _summary(row)
    db.commit()
    return _response(result)


@router.get(PATH + "/route-preview")
def route_preview(merchant_id: UUID, application_id: UUID, db: Session = Depends(get_db),
                  user: User = Depends(_network_admin)):
    mid, aid = str(merchant_id), str(application_id)
    app, row = _owned(db, mid, aid)
    master, config = _master(db, row.master_application_id, app)
    if row.master_profile_version != master.version or row.state != "reviewed":
        raise HTTPException(409, "Current reviewed sandbox profile required")
    try:
        envelope = test_envelope(config.certificate_id, config.test_application_id, "Debit", {})
        request = attach_submerchant(config, _fixture(row, mid, config), merchant_id=mid, request=envelope)
    except ValueError:
        raise HTTPException(409, "PayFac route unavailable") from None
    # Only the non-secret merchant descriptors, not a runnable request.
    return _response({**_summary(row), "provider_mode":"Test",
                      "merchant_fields":{key:request["Transaction"][key] for key in FIELDS}})


class RecurringMappingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recurring_application_id: UUID
    expected_recurring_profile_version: int = Field(gt=0, strict=True)


def _mapping_summary(profile, mapping):
    return {**_summary(profile),
            "initial_application_id": profile.master_application_id,
            "initial_profile_version": profile.master_profile_version,
            "recurring_application_id": mapping.recurring_application_id,
            "recurring_profile_version": mapping.recurring_profile_version,
            "mapping_state": "reviewed" if mapping.reviewed_by else "pending"}


@router.post(PATH + "/recurring-mapping", status_code=201)
def propose_recurring_mapping(merchant_id: UUID, application_id: UUID, data: RecurringMappingInput,
                              db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    mid, aid = str(merchant_id), str(application_id)
    app, profile = _owned(db, mid, aid)
    rid = str(data.recurring_application_id)
    _validate_mapping(db, app, profile, rid, data.expected_recurring_profile_version)
    # The platform master lock acquired above serializes registrations.
    if db.get(IVeriPayfacRecurringMapping, aid) is not None:
        raise HTTPException(409, "Recurring mapping already exists")
    if db.scalar(select(IVeriPayfacRecurringMapping.application_id).where(
            IVeriPayfacRecurringMapping.recurring_application_id != rid).limit(1)):
        raise HTTPException(409, "One shared recurring master application is supported")
    mapping = IVeriPayfacRecurringMapping(application_id=aid, recurring_application_id=rid,
        recurring_profile_version=data.expected_recurring_profile_version, proposed_by=str(user.id))
    try:
        db.add(mapping)
        db.flush()
        _audit(db, user, mid, profile, "recurring_mapping_proposed")
        result = _mapping_summary(profile, mapping)
        db.commit()
        return _response(result, 201)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Conflicting recurring mapping") from None


@router.get(PATH + "/recurring-mapping")
def retrieve_recurring_mapping(merchant_id: UUID, application_id: UUID, db: Session = Depends(get_db),
                               user: User = Depends(_network_admin)):
    _, profile, mapping = _owned_mapping(db, str(merchant_id), str(application_id))
    return _response(_mapping_summary(profile, mapping))


class RecurringRenewalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_previous_version: int = Field(gt=0, strict=True)
    expected_recurring_profile_version: int = Field(gt=0, strict=True)


class RecurringReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_recurring_profile_version: int = Field(gt=0, strict=True)


@router.post(PATH + "/recurring-mapping/renew", status_code=201)
def renew_recurring_mapping(merchant_id: UUID, application_id: UUID, data: RecurringRenewalInput,
                            db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    """Restage only the SAME recurring role at a higher credential version."""
    mid, aid = str(merchant_id), str(application_id)
    app, profile, mapping = _owned_mapping(db, mid, aid)
    old_version = mapping.recurring_profile_version
    new_version = data.expected_recurring_profile_version
    if old_version != data.expected_previous_version or new_version <= old_version:
        raise HTTPException(409, "Current prior version and newer staged version required")
    _validate_mapping(db, app, profile, mapping.recurring_application_id, new_version)
    # The same master and tenant locks protect archive + replacement as one transaction.
    # Never rewrite installments, mandates, fee quotes, or prior approvals.
    history = IVeriPayfacRecurringMappingHistory(application_id=aid,
        recurring_application_id=mapping.recurring_application_id,
        recurring_profile_version=old_version, replacement_profile_version=new_version,
        proposed_by=mapping.proposed_by, reviewed_by=mapping.reviewed_by,
        superseded_by=str(user.id), original_created_at=mapping.created_at,
        original_updated_at=mapping.updated_at)
    try:
        db.add(history)
        mapping.recurring_profile_version = new_version
        mapping.proposed_by, mapping.reviewed_by = str(user.id), None
        mapping.created_at = utcnow()
        db.flush()
        _audit(db, user, mid, profile, "recurring_mapping_renewed")
        result = _mapping_summary(profile, mapping)
        db.commit()
        return _response(result, 201)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Conflicting recurring mapping renewal") from None


@router.get(PATH + "/recurring-mapping/history")
def recurring_mapping_history(merchant_id: UUID, application_id: UUID,
                              before_version: int | None = Query(default=None, gt=0),
                              limit: int = Query(default=50, ge=1, le=100),
                              db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    _, profile, mapping = _owned_mapping(db, str(merchant_id), str(application_id))
    query = select(IVeriPayfacRecurringMappingHistory).where(
        IVeriPayfacRecurringMappingHistory.application_id == profile.application_id)
    if before_version is not None:
        query = query.where(IVeriPayfacRecurringMappingHistory.recurring_profile_version < before_version)
    rows = db.scalars(query.order_by(IVeriPayfacRecurringMappingHistory.recurring_profile_version.desc())
                      .limit(limit + 1)).all()
    return _response({"application_id": profile.application_id, "source": "sandbox_rehearsal",
        "history": [dict(recurring_application_id=row.recurring_application_id,
            recurring_profile_version=row.recurring_profile_version,
            replacement_profile_version=row.replacement_profile_version,
            mapping_state="reviewed" if row.reviewed_by else "pending",
            proposed_by=row.proposed_by, reviewed_by=row.reviewed_by, superseded_by=row.superseded_by,
            original_created_at=row.original_created_at.isoformat(),
            original_updated_at=row.original_updated_at.isoformat()) for row in rows[:limit]],
        "next_before_version": rows[limit - 1].recurring_profile_version if len(rows) > limit else None,
        "execution_authorized": False, "dispatch_enabled": False, "posting_enabled": False,
        "live_enabled": False})


@router.post(PATH + "/recurring-mapping/review")
def review_recurring_mapping(merchant_id: UUID, application_id: UUID, data: RecurringReviewInput | None = None,
                             db: Session = Depends(get_db),
                             user: User = Depends(_network_admin)):
    mid, aid = str(merchant_id), str(application_id)
    app, profile, mapping = _owned_mapping(db, mid, aid)
    _validate_mapping(db, app, profile, mapping.recurring_application_id, mapping.recurring_profile_version)
    renewed = db.scalar(select(IVeriPayfacRecurringMappingHistory.application_id).where(
        IVeriPayfacRecurringMappingHistory.application_id == aid).limit(1))
    if ((data is None and renewed is not None) or
            (data is not None and data.expected_recurring_profile_version != mapping.recurring_profile_version)):
        raise HTTPException(409, "Explicit current recurring version required for renewal review")
    if mapping.reviewed_by is not None or mapping.proposed_by == str(user.id):
        raise HTTPException(409, "Independent recurring mapping review required")
    mapping.reviewed_by = str(user.id)
    _audit(db, user, mid, profile, "recurring_mapping_reviewed")
    result = _mapping_summary(profile, mapping)
    db.commit()
    return _response(result)


@router.get(PATH + "/recurring-mapping/route-preview")
def recurring_route_preview(merchant_id: UUID, application_id: UUID, db: Session = Depends(get_db),
                            user: User = Depends(_network_admin)):
    mid, aid = str(merchant_id), str(application_id)
    route = _resolve_recurring_route(db, merchant_id=mid, application_id=aid)
    return _response({**_mapping_summary(route.profile, route.mapping), "provider_mode": "Test",
                      "merchant_fields": route.merchant_fields()})


class SettlementPreviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider_cost_minor: int = Field(ge=0, le=9999999999, strict=True)
    confirm_synthetic_only: bool = Field(strict=True)


@router.post(PATH + "/installments/{installment_id}/settlement-preview")
def installment_settlement_preview(merchant_id: UUID, application_id: UUID,
        installment_id: UUID, data: SettlementPreviewInput,
        db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    from services.payfac_settlement import preview_installment_settlement
    if not data.confirm_synthetic_only:
        raise HTTPException(422, "Explicit synthetic-only confirmation required")
    try:
        result = preview_installment_settlement(db, merchant_id=str(merchant_id),
            application_id=str(application_id), installment_id=str(installment_id),
            provider_cost_minor=data.provider_cost_minor)
        db.commit()
    except (ValueError, IntegrityError):
        db.rollback()
        raise HTTPException(409, "Current scoped PayFac settlement preview unavailable") from None
    return _response(result)


class CommissionDestinationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_reference: UUID
    confirm_synthetic_only: bool = Field(strict=True)


def _destination_action(db, user, merchant_id, application_id, action, **kwargs):
    from services import payfac_commission as commission
    try:
        row = action(db, merchant_id=merchant_id, application_id=application_id, **kwargs)
        write_audit(db, actor_type="user", actor_id=str(user.id), merchant_id=merchant_id,
            action="iveri.payfac." + action.__name__, resource_type="iveri_payfac_commission_destination",
            resource_id=application_id, metadata={"state":row.state,"master_profile_version":row.master_profile_version,"execution_authorized":False})
        result = commission.destination_payload(row)
        db.commit()
        return _response(result, 201 if action in (commission.propose_destination, commission.renew_destination) else 200)
    except (ValueError, IntegrityError):
        db.rollback()
        raise HTTPException(409, "Scoped master commission destination unavailable") from None


@router.post(PATH + "/commission-destination", status_code=201)
def propose_commission_destination(merchant_id: UUID, application_id: UUID, data: CommissionDestinationInput,
        db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    from services.payfac_commission import propose_destination
    if not data.confirm_synthetic_only or not data.account_reference.int:
        raise HTTPException(422, "Explicit nonzero synthetic reference required")
    return _destination_action(db, user, str(merchant_id), str(application_id), propose_destination,
        account_reference=str(data.account_reference), actor_id=str(user.id))


@router.get(PATH + "/commission-destination")
def retrieve_commission_destination(merchant_id: UUID, application_id: UUID,
        db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    from services.payfac_commission import get_destination, destination_payload
    try:
        return _response(destination_payload(get_destination(db, merchant_id=str(merchant_id),
            application_id=str(application_id))))
    except ValueError:
        raise HTTPException(404, "Scoped master commission destination unavailable") from None


class CommissionRenewalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_previous_version: int = Field(gt=0, strict=True)
    expected_master_profile_version: int = Field(gt=0, strict=True)


class CommissionReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_master_profile_version: int = Field(gt=0, strict=True)


@router.post(PATH + "/commission-destination/renew", status_code=201)
def renew_commission_destination(merchant_id: UUID, application_id: UUID, data: CommissionRenewalInput,
        db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    from services.payfac_commission import renew_destination
    return _destination_action(db, user, str(merchant_id), str(application_id), renew_destination,
        actor_id=str(user.id), expected_previous_version=data.expected_previous_version,
        expected_master_profile_version=data.expected_master_profile_version)


@router.get(PATH + "/commission-destination/history")
def commission_destination_history(merchant_id: UUID, application_id: UUID,
        before_version: int | None = Query(default=None, gt=0),
        limit: int = Query(default=50, ge=1, le=100),
        db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    from services.payfac_commission import destination_history
    try:
        return _response(destination_history(db, merchant_id=str(merchant_id), application_id=str(application_id),
            before_version=before_version, limit=limit))
    except ValueError:
        raise HTTPException(404, "Scoped master commission destination unavailable") from None


@router.post(PATH + "/commission-destination/review")
def review_commission_destination(merchant_id: UUID, application_id: UUID, data: CommissionReviewInput | None = None,
        db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    from services.payfac_commission import review_destination
    return _destination_action(db, user, str(merchant_id), str(application_id), review_destination,
        actor_id=str(user.id), expected_master_profile_version=data.expected_master_profile_version if data else None)


@router.post(PATH + "/commission-destination/suspend")
def suspend_commission_destination(merchant_id: UUID, application_id: UUID,
        db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    from services.payfac_commission import suspend_destination
    return _destination_action(db, user, str(merchant_id), str(application_id), suspend_destination)


MinorAmount = Annotated[int, Field(ge=0, le=9999999999, strict=True)]


class SplitEvidenceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm_synthetic_only: bool = Field(strict=True)
    report_reference: UUID
    company_reference: UUID
    commission_reference: UUID
    merchant_sub_id: str = Field(pattern=r"^TEST-[A-Z0-9_-]{1,59}$")
    gross_minor: MinorAmount
    provider_cost_minor: MinorAmount
    company_bank_minor: MinorAmount
    platform_bank_minor: MinorAmount


@router.post(PATH + "/installments/{installment_id}/split-reconciliation")
def reconcile_installment_split(merchant_id: UUID, application_id: UUID, installment_id: UUID,
        data: SplitEvidenceInput, db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    from services.payfac_split_reconciliation import reconcile_split_fixture
    if not data.confirm_synthetic_only or not data.report_reference.int:
        raise HTTPException(422, "Explicit synthetic report required")
    try:
        result, created = reconcile_split_fixture(db, merchant_id=str(merchant_id),
            application_id=str(application_id), installment_id=str(installment_id), actor_id=str(user.id),
            **data.model_dump(mode="json", exclude={"confirm_synthetic_only"}))
        if created:
            write_audit(db, actor_type="user", actor_id=str(user.id), merchant_id=str(merchant_id),
                action="iveri.payfac.split_reconciled_offline", resource_type="iveri_payfac_split_evidence",
                resource_id=str(installment_id), metadata={"state":"synthetic_match","execution_authorized":False})
        db.commit()
        return _response(result, 201 if created else 200)
    except (ValueError, IntegrityError):
        db.rollback()
        raise HTTPException(409, "Scoped synthetic split report unavailable or mismatched") from None


@router.get(PATH + "/installments/{installment_id}/split-reconciliation")
def retrieve_installment_split(merchant_id: UUID, application_id: UUID, installment_id: UUID,
        db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    from services.payfac_split_reconciliation import get_split_evidence
    try:
        return _response(get_split_evidence(db, merchant_id=str(merchant_id),
            application_id=str(application_id), installment_id=str(installment_id)))
    except ValueError:
        raise HTTPException(404, "Scoped split evidence unavailable") from None



class DisbursementInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm_synthetic_only: bool = Field(strict=True)
    borrower_reference: UUID
    principal_minor: Annotated[int, Field(ge=1, le=9999999999, strict=True)]
    commission_bps: Annotated[int, Field(ge=0, le=10000, strict=True)]
    provider_cost_minor: MinorAmount


DISBURSEMENT_PATH = PATH + "/disbursements/{loan_reference}"


def _disbursement_action(db, user, merchant_id, application_id, loan_reference, *, data=None):
    from services import payfac_disbursement as disbursement
    scope = dict(merchant_id=merchant_id, application_id=application_id, loan_reference=loan_reference)
    try:
        if data is not None:
            row, changed = disbursement.propose(db, **scope, actor_id=str(user.id),
                **data.model_dump(mode="json", exclude={"confirm_synthetic_only"}))
        else:
            row = disbursement.review(db, **scope, actor_id=str(user.id))
            changed = True
        if changed:
            write_audit(db, actor_type="user", actor_id=str(user.id), merchant_id=merchant_id,
                action="iveri.payfac.disbursement_" + ("proposed" if data is not None else "reviewed"),
                resource_type="iveri_payfac_disbursement", resource_id=loan_reference,
                metadata={"application_id":application_id,"state":row.state,"execution_authorized":False})
            payfac_events.record(db, merchant_id=merchant_id, application_id=application_id,
                                 kind="disbursement", row=row)
        result = disbursement.payload(row)
        db.commit()
        return _response(result, 201 if data is not None and changed else 200)
    except routing.PayfacRouteError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, str(exc)) from None
    except (ValueError, IntegrityError):
        db.rollback()
        raise HTTPException(409, "Scoped synthetic disbursement unavailable or conflicting") from None


@router.post(DISBURSEMENT_PATH, status_code=201)
def propose_disbursement(merchant_id: UUID, application_id: UUID, loan_reference: UUID,
        data: DisbursementInput, db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    if not data.confirm_synthetic_only or not loan_reference.int or not data.borrower_reference.int:
        raise HTTPException(422, "Explicit nonzero synthetic loan and borrower references required")
    return _disbursement_action(db, user, str(merchant_id), str(application_id), str(loan_reference), data=data)


@router.get(DISBURSEMENT_PATH)
def retrieve_disbursement(merchant_id: UUID, application_id: UUID, loan_reference: UUID,
        db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    from services import payfac_disbursement as disbursement
    try:
        return _response(disbursement.payload(disbursement.retrieve(db, merchant_id=str(merchant_id),
            application_id=str(application_id), loan_reference=str(loan_reference))))
    except (ValueError, IntegrityError):
        raise HTTPException(404, "Scoped synthetic loan instruction unavailable") from None


@router.post(DISBURSEMENT_PATH + "/review")
def review_disbursement(merchant_id: UUID, application_id: UUID, loan_reference: UUID,
        db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    return _disbursement_action(db, user, str(merchant_id), str(application_id), str(loan_reference))


class BeneficiaryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm_synthetic_only: bool = Field(strict=True)
    account_reference: UUID


BENEFICIARY_PATH = PATH + "/beneficiaries/{borrower_reference}"


def _beneficiary_action(db, user, merchant_id, application_id, borrower_reference, action, **extra):
    from services import payfac_beneficiary as beneficiary
    scope = dict(merchant_id=merchant_id, application_id=application_id,
                 borrower_reference=borrower_reference, actor_id=str(user.id))
    try:
        if action == "propose":
            row, changed = beneficiary.propose(db, **scope, **extra)
        else:
            operation = {"review": beneficiary.review, "suspend": beneficiary.suspend, "renew": beneficiary.renew}[action]
            row, changed = operation(db, **scope, **extra), True
        if changed:
            write_audit(db, actor_type="user", actor_id=str(user.id), merchant_id=merchant_id,
                action="iveri.payfac.beneficiary_" + action, resource_type="iveri_payfac_beneficiary",
                resource_id=borrower_reference, metadata={"application_id":application_id,
                    "state":row.state,"master_profile_version":row.master_profile_version,"execution_authorized":False})
            payfac_events.record(db, merchant_id=merchant_id, application_id=application_id,
                                 kind="beneficiary", row=row, renewal=action == "renew")
        result = beneficiary.payload(row)
        db.commit()
        return _response(result, 201 if action in ("propose", "renew") and changed else 200)
    except routing.PayfacRouteError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, str(exc)) from None
    except (ValueError, IntegrityError):
        db.rollback()
        raise HTTPException(409, "Scoped synthetic beneficiary unavailable or conflicting") from None


@router.post(BENEFICIARY_PATH, status_code=201)
def propose_beneficiary(merchant_id: UUID, application_id: UUID, borrower_reference: UUID,
        data: BeneficiaryInput, db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    if not data.confirm_synthetic_only or not borrower_reference.int or not data.account_reference.int:
        raise HTTPException(422, "Explicit nonzero synthetic borrower and beneficiary references required")
    return _beneficiary_action(db, user, str(merchant_id), str(application_id), str(borrower_reference),
        "propose", account_reference=str(data.account_reference))


@router.get(BENEFICIARY_PATH)
def retrieve_beneficiary(merchant_id: UUID, application_id: UUID, borrower_reference: UUID,
        db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    from services import payfac_beneficiary as beneficiary
    try:
        return _response(beneficiary.payload(beneficiary.retrieve(db, merchant_id=str(merchant_id),
            application_id=str(application_id), borrower_reference=str(borrower_reference))))
    except (ValueError, IntegrityError):
        raise HTTPException(404, "Scoped synthetic beneficiary unavailable") from None


class BeneficiaryRenewalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_previous_version: int = Field(gt=0, strict=True)
    expected_master_profile_version: int = Field(gt=0, strict=True)


class BeneficiaryReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_master_profile_version: int = Field(gt=0, strict=True)


@router.post(BENEFICIARY_PATH + "/renew", status_code=201)
def renew_beneficiary(merchant_id: UUID, application_id: UUID, borrower_reference: UUID,
        data: BeneficiaryRenewalInput, db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    return _beneficiary_action(db, user, str(merchant_id), str(application_id), str(borrower_reference),
        "renew", **data.model_dump())


@router.get(BENEFICIARY_PATH + "/history")
def beneficiary_history(merchant_id: UUID, application_id: UUID, borrower_reference: UUID,
        before_version: int | None = Query(default=None, gt=0),
        limit: int = Query(default=50, ge=1, le=100),
        db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    from services import payfac_beneficiary as beneficiary
    try:
        return _response(beneficiary.history(db, merchant_id=str(merchant_id), application_id=str(application_id),
            borrower_reference=str(borrower_reference), before_version=before_version, limit=limit))
    except ValueError:
        raise HTTPException(404, "Scoped synthetic beneficiary unavailable") from None


@router.post(BENEFICIARY_PATH + "/review")
def review_beneficiary(merchant_id: UUID, application_id: UUID, borrower_reference: UUID,
        data: BeneficiaryReviewInput | None = None,
        db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    return _beneficiary_action(db, user, str(merchant_id), str(application_id), str(borrower_reference), "review",
        expected_master_profile_version=data.expected_master_profile_version if data else None)


@router.post(BENEFICIARY_PATH + "/suspend")
def suspend_beneficiary(merchant_id: UUID, application_id: UUID, borrower_reference: UUID,
        db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    return _beneficiary_action(db, user, str(merchant_id), str(application_id), str(borrower_reference), "suspend")


@router.get(DISBURSEMENT_PATH + "/readiness")
def disbursement_readiness(merchant_id: UUID, application_id: UUID, loan_reference: UUID,
        db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    from services.payfac_beneficiary import readiness
    try:
        return _response(readiness(db, merchant_id=str(merchant_id),
            application_id=str(application_id), loan_reference=str(loan_reference)))
    except (ValueError, IntegrityError):
        raise HTTPException(404, "Scoped synthetic loan instruction unavailable") from None


# Developer-facing status endpoints. Credentials determine both merchant and
# application; no caller-selected tenant, master, bank references or review.
DEVELOPER_PATH = "/payments/payfac"
DISBURSEMENT_READ_SCOPE = "payments:disbursements:test"


def _developer_context(ctx: MerchantContext = Depends(merchant_context)):
    if (set(ctx.api_key.scopes or []) != {DISBURSEMENT_READ_SCOPE}
            or ctx.application.environment != "test"
            or not ctx.api_key.prefix.startswith("ipb_test_")):
        raise HTTPException(403, "Dedicated test disbursement permission required",
                            headers={"Cache-Control": "no-store"})
    return ctx


def _developer_scope(ctx):
    return dict(merchant_id=str(ctx.merchant.id), application_id=str(ctx.application.id))


def _developer_unavailable():
    # Identical response for missing, invalid or inaccessible scoped records.
    return HTTPException(404, "Scoped synthetic record unavailable",
                         headers={"Cache-Control": "no-store"})


def _developer_disbursement(data):
    # Deliberate allowlist: never serialize provider configuration, funding or
    # settlement references, beneficiary account UUIDs or administrator IDs.
    return {key: data[key] for key in (
        "merchant_id", "application_id", "loan_reference", "borrower_reference",
        "principal_minor", "borrower_credit_minor", "commission_bps",
        "commission_minor", "provider_cost_minor", "lender_debit_minor",
        "currency", "state", "funds_flow", "commission_model", "source",
        "bank_accounts_verified", "funds_verified", "provider_certified",
        "bank_disbursement_approved", "dispatch_enabled", "posting_enabled",
        "execution_authorized", "live_enabled")}


@router.get(DEVELOPER_PATH + "/disbursements/{loan_reference}")
def developer_disbursement(loan_reference: UUID, db: Session = Depends(get_db),
                           ctx: MerchantContext = Depends(_developer_context)):
    from services import payfac_disbursement as disbursement
    try:
        row = disbursement.retrieve(db, **_developer_scope(ctx), loan_reference=str(loan_reference))
        return _response(_developer_disbursement(disbursement.payload(row)))
    except (ValueError, IntegrityError):
        raise _developer_unavailable() from None


@router.get(DEVELOPER_PATH + "/disbursements/{loan_reference}/readiness")
def developer_disbursement_readiness(loan_reference: UUID, db: Session = Depends(get_db),
                                     ctx: MerchantContext = Depends(_developer_context)):
    from services import payfac_beneficiary as beneficiary
    try:
        data = beneficiary.readiness(db, **_developer_scope(ctx), loan_reference=str(loan_reference))
        result = _developer_disbursement(data)
        result.update(rehearsal_ready=data["rehearsal_ready"],
                      readiness_reason=data["readiness_reason"],
                      beneficiary_verified=False)
        return _response(result)
    except (ValueError, IntegrityError):
        raise _developer_unavailable() from None


@router.get(DEVELOPER_PATH + "/beneficiaries/{borrower_reference}")
def developer_beneficiary(borrower_reference: UUID, db: Session = Depends(get_db),
                          ctx: MerchantContext = Depends(_developer_context)):
    from services import payfac_beneficiary as beneficiary
    try:
        data = beneficiary.payload(beneficiary.retrieve(
            db, **_developer_scope(ctx), borrower_reference=str(borrower_reference)))
        return _response(_developer_beneficiary_payload(data))
    except (ValueError, IntegrityError):
        raise _developer_unavailable() from None


def _developer_beneficiary_payload(data):
    return {key: data[key] for key in (
        "application_id", "borrower_reference", "state", "source",
        "bank_accounts_verified", "beneficiary_verified", "provider_certified",
        "dispatch_enabled", "posting_enabled", "execution_authorized", "live_enabled")}


# A separate, proposal-only permission. In particular, do not expand the
# existing read-only key or expose any of the administrator review routes.
DISBURSEMENT_SUBMIT_SCOPE = "payments:disbursements:submit:test"


def _developer_submit_context(ctx: MerchantContext = Depends(merchant_context)):
    if (set(ctx.api_key.scopes or []) != {DISBURSEMENT_SUBMIT_SCOPE}
            or ctx.application.environment != "test"
            or not ctx.api_key.prefix.startswith("ipb_test_")):
        raise HTTPException(403, "Dedicated test submission permission required",
                            headers={"Cache-Control": "no-store"})
    return ctx


@router.get(DEVELOPER_PATH + "/context")
def developer_payfac_context(ctx: MerchantContext = Depends(merchant_context)):
    """Identify the key's own test application without exposing any financial records."""
    scopes = set(ctx.api_key.scopes or [])
    if scopes == {DISBURSEMENT_READ_SCOPE}:
        _developer_context(ctx)
        scope = DISBURSEMENT_READ_SCOPE
    elif scopes == {DISBURSEMENT_SUBMIT_SCOPE}:
        _developer_submit_context(ctx)
        scope = DISBURSEMENT_SUBMIT_SCOPE
    else:
        raise HTTPException(403, "Dedicated test PayFac permission required",
                            headers={"Cache-Control": "no-store"})
    return _response(dict(**_developer_scope(ctx), scope=scope, environment="test",
        source="sandbox_rehearsal", bank_accounts_verified=False, provider_certified=False,
        dispatch_enabled=False, posting_enabled=False, execution_authorized=False, live_enabled=False))


def _developer_submission_conflict():
    return HTTPException(409, "Scoped synthetic proposal unavailable or conflicting",
                         headers={"Cache-Control": "no-store"})


def _developer_submission_audit(db, ctx, *, kind, reference, state):
    # The authenticated key ID is the proposer; never a caller-selected user
    # ID or the key secret. Existing platform-admin review remains separate.
    write_audit(db, actor_type="api_key", actor_id=str(ctx.api_key.id),
                merchant_id=str(ctx.merchant.id),
                action="iveri.payfac." + kind + "_proposed",
                resource_type="iveri_payfac_" + kind, resource_id=reference,
                metadata={"application_id":str(ctx.application.id), "state":state,
                          "source":"developer_rehearsal", "execution_authorized":False})


@router.post(DEVELOPER_PATH + "/disbursements/{loan_reference}", status_code=201)
def submit_developer_disbursement(loan_reference: UUID, data: DisbursementInput,
                                  db: Session = Depends(get_db),
                                  ctx: MerchantContext = Depends(_developer_submit_context)):
    from services import payfac_disbursement as disbursement
    if not data.confirm_synthetic_only or not loan_reference.int or not data.borrower_reference.int:
        raise HTTPException(422, "Explicit nonzero synthetic loan and borrower references required",
                            headers={"Cache-Control": "no-store"})
    reference = str(loan_reference)
    try:
        row, changed = disbursement.propose(db, **_developer_scope(ctx),
            loan_reference=reference, actor_id=str(ctx.api_key.id),
            **data.model_dump(mode="json", exclude={"confirm_synthetic_only"}))
        if changed:
            _developer_submission_audit(db, ctx, kind="disbursement",
                                        reference=reference, state=row.state)
            payfac_events.record(db, **_developer_scope(ctx), kind="disbursement", row=row)
        result = _developer_disbursement(disbursement.payload(row))
        db.commit()
        return _response(result, 201 if changed else 200)
    except (ValueError, IntegrityError):
        db.rollback()
        raise _developer_submission_conflict() from None


@router.post(DEVELOPER_PATH + "/beneficiaries/{borrower_reference}", status_code=201)
def submit_developer_beneficiary(borrower_reference: UUID, data: BeneficiaryInput,
                                 db: Session = Depends(get_db),
                                 ctx: MerchantContext = Depends(_developer_submit_context)):
    from services import payfac_beneficiary as beneficiary
    if not data.confirm_synthetic_only or not borrower_reference.int or not data.account_reference.int:
        raise HTTPException(422, "Explicit nonzero synthetic borrower and beneficiary references required",
                            headers={"Cache-Control": "no-store"})
    reference = str(borrower_reference)
    try:
        row, changed = beneficiary.propose(db, **_developer_scope(ctx),
            borrower_reference=reference, account_reference=str(data.account_reference),
            actor_id=str(ctx.api_key.id))
        if changed:
            _developer_submission_audit(db, ctx, kind="beneficiary",
                                        reference=reference, state=row.state)
            payfac_events.record(db, **_developer_scope(ctx), kind="beneficiary", row=row)
        result = _developer_beneficiary_payload(beneficiary.payload(row))
        db.commit()
        return _response(result, 201 if changed else 200)
    except (ValueError, IntegrityError):
        db.rollback()
        raise _developer_submission_conflict() from None


# The existing read-only rehearsal permission can consume its own status
# history; the submit credential cannot. No subscription or dispatch API.
@router.get(DEVELOPER_PATH + "/events")
def developer_payfac_events(db: Session = Depends(get_db),
                            ctx: MerchantContext = Depends(_developer_context),
                            limit: int = Query(50, ge=1, le=100),
                            before: str | None = Query(None, pattern=r"^evt_[A-Za-z0-9]{1,22}$")):
    result = payfac_events.history(db, **_developer_scope(ctx), limit=limit, before=before)
    if result is None:
        raise _developer_unavailable()
    return _response(result)


@router.get(DEVELOPER_PATH + "/events/{event_id}/webhook-preview")
def developer_payfac_webhook_preview(event_id: str, db: Session = Depends(get_db),
                                     ctx: MerchantContext = Depends(_developer_context)):
    event = payfac_events.find(db, **_developer_scope(ctx), event_id=event_id)
    if event is None:
        raise _developer_unavailable()
    return _response(payfac_events.webhook_preview(event))


class PayfacCredentialInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2, max_length=120)
    scope: Literal["payments:disbursements:test", "payments:disbursements:submit:test"]
    validity_days: Annotated[int, Field(strict=True, ge=1, le=90)] = 30


def _credential_action(db, user, merchant_id, application_id, operation, **extra):
    try:
        result = operation(db, merchant_id=str(merchant_id), application_id=str(application_id),
                           **({"user_id": str(user.id)} if operation != payfac_developer_credentials.list_keys else {}),
                           **extra)
        db.commit()
        return _response(result, 201 if operation in (
            payfac_developer_credentials.issue, payfac_developer_credentials.rotate) else 200)
    except routing.PayfacRouteError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, str(exc), headers={"Cache-Control": "no-store"}) from None
    except (ValueError, IntegrityError):
        db.rollback()
        raise HTTPException(409, "Scoped PayFac credential operation unavailable",
                            headers={"Cache-Control": "no-store"}) from None


@router.get(PATH + "/developer-credentials")
def list_payfac_developer_credentials(merchant_id: UUID, application_id: UUID,
        db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    return _credential_action(db, user, merchant_id, application_id,
                              payfac_developer_credentials.list_keys)


@router.post(PATH + "/developer-credentials", status_code=201)
def issue_payfac_developer_credential(merchant_id: UUID, application_id: UUID, data: PayfacCredentialInput,
        db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    return _credential_action(db, user, merchant_id, application_id, payfac_developer_credentials.issue,
                              name=data.name, scope=data.scope, days=data.validity_days)


@router.post(PATH + "/developer-credentials/{key_id}/rotate", status_code=201)
def rotate_payfac_developer_credential(merchant_id: UUID, application_id: UUID, key_id: UUID,
        db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    return _credential_action(db, user, merchant_id, application_id,
                              payfac_developer_credentials.rotate, key_id=str(key_id))


@router.post(PATH + "/developer-credentials/{key_id}/revoke")
def revoke_payfac_developer_credential(merchant_id: UUID, application_id: UUID, key_id: UUID,
        db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    return _credential_action(db, user, merchant_id, application_id,
                              payfac_developer_credentials.revoke, key_id=str(key_id))


@router.get(PATH + "/certification-readiness")
def payfac_certification_readiness(merchant_id: UUID, application_id: UUID,
        db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    """Current local settings and historical counts; never overrides release gates."""
    from services.payfac_certification import inventory
    try:
        return _response(inventory(db, merchant_id=str(merchant_id), application_id=str(application_id)))
    except routing.PayfacRouteError as exc:
        raise HTTPException(exc.status_code, str(exc), headers={"Cache-Control": "no-store"}) from None
    except ValueError:
        raise HTTPException(409, "PayFac evidence inventory unavailable",
                            headers={"Cache-Control": "no-store"}) from None
    finally:
        db.rollback()
