"""Admin-only sandbox PayFac profile staging; no bank, payment or payout execution."""
from typing import Annotated
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from database.models import Application, Merchant, PlatformMerchantSettings, User
from database.models.iveri import IVeriEnvironmentProfile
from database.models.iveri_payfac import IVeriPayfacProfile, IVeriPayfacRecurringMapping
from database.session import get_db
from providers.iveri.config import IVeriTestConfig
from providers.iveri.contracts import test_envelope
from providers.iveri.environment_profiles import _decode
from providers.iveri.payfac import SubmerchantFixture, attach_submerchant, FIELDS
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


def _application(db, merchant_id, application_id):
    result = db.scalar(select(Application).join(Merchant, Application.merchant_id == Merchant.id)
        .where(Application.id == application_id, Application.merchant_id == merchant_id,
               Application.environment == "test", Application.status == "active",
               Merchant.status == "active"))
    if result is None:
        raise HTTPException(404, "Active test company application unavailable")
    return result


def _master(db, master_application_id, tenant_application, *, product="collections"):
    # A single registered platform master; serialize all PayFac registrations.
    master = db.scalar(select(PlatformMerchantSettings)
        .where(PlatformMerchantSettings.active.is_(True)).with_for_update())
    if master is None or master.merchant_id == tenant_application.merchant_id:
        raise HTTPException(409, "Distinct registered platform master required")
    app = _application(db, master.merchant_id, master_application_id)
    row = db.get(IVeriEnvironmentProfile, app.id, with_for_update=True, populate_existing=True)
    if row is None or row.environment != "sandbox" or row.state != "staged":
        raise HTTPException(409, "Staged master sandbox credentials required")
    try:
        profile = _decode(row, master.merchant_id)
        if profile.currency != "LSL" or product not in profile.products:
            raise ValueError("Master collection configuration required")
        config = IVeriTestConfig(str(profile.certificate_id), str(profile.provider_application_id))
    except ValueError:
        raise HTTPException(409, "Master sandbox profile unavailable") from None
    return row, config


def _fixture(row, merchant_id, config):
    return SubmerchantFixture(merchant_id, config.test_application_id, row.sub_id, row.name,
        row.city, row.region, row.postal_code, row.address, row.category_code,
        rehearsal_enabled=row.state == "reviewed", suspended=row.state == "suspended")


def _owned(db, merchant_id, application_id):
    app = _application(db, merchant_id, application_id)
    row = db.get(IVeriPayfacProfile, app.id, with_for_update=True, populate_existing=True)
    if row is None:
        raise HTTPException(404, "PayFac profile unavailable")
    return app, row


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
        resource_id=row.application_id, metadata={"state":row.state,"execution_authorized":False})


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


@router.post(PATH + "/review")
def review(merchant_id: UUID, application_id: UUID, db: Session = Depends(get_db),
           user: User = Depends(_network_admin)):
    mid, aid = str(merchant_id), str(application_id)
    app, row = _owned(db, mid, aid)
    master, _ = _master(db, row.master_application_id, app)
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


def _validate_mapping(db, app, profile, recurring_id, recurring_version):
    # The existing master application is the initial role. Both roles must
    # belong to the current registered master and have current staged credentials.
    initial, initial_config = _master(db, profile.master_application_id, app)
    if profile.state != "reviewed" or initial.version != profile.master_profile_version:
        raise HTTPException(409, "Current reviewed company profile required")
    if recurring_id == profile.master_application_id or recurring_id == profile.application_id:
        raise HTTPException(409, "Separate recurring master application required")
    recurring, config = _master(db, recurring_id, app, product="recurring")
    if (recurring.version != recurring_version or
            UUID(config.test_application_id) == UUID(initial_config.test_application_id)):
        raise HTTPException(409, "Distinct current recurring credentials required")
    return config


def _owned_mapping(db, merchant_id, application_id):
    app, profile = _owned(db, merchant_id, application_id)
    mapping = db.get(IVeriPayfacRecurringMapping, profile.application_id,
                     with_for_update=True, populate_existing=True)
    if mapping is None:
        raise HTTPException(404, "Recurring mapping unavailable")
    return app, profile, mapping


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


@router.post(PATH + "/recurring-mapping/review")
def review_recurring_mapping(merchant_id: UUID, application_id: UUID, db: Session = Depends(get_db),
                             user: User = Depends(_network_admin)):
    mid, aid = str(merchant_id), str(application_id)
    app, profile, mapping = _owned_mapping(db, mid, aid)
    _validate_mapping(db, app, profile, mapping.recurring_application_id, mapping.recurring_profile_version)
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
    app, profile, mapping = _owned_mapping(db, mid, aid)
    if not mapping.reviewed_by or mapping.reviewed_by == mapping.proposed_by:
        raise HTTPException(409, "Reviewed recurring mapping required")
    config = _validate_mapping(db, app, profile, mapping.recurring_application_id,
                               mapping.recurring_profile_version)
    try:
        envelope = test_envelope(config.certificate_id, config.test_application_id, "Debit", {})
        request = attach_submerchant(config, _fixture(profile, mid, config), merchant_id=mid, request=envelope)
    except ValueError:
        raise HTTPException(409, "Recurring PayFac route unavailable") from None
    return _response({**_mapping_summary(profile, mapping), "provider_mode": "Test",
                      "merchant_fields": {key: request["Transaction"][key] for key in FIELDS}})
