"""Master commission destination staging, isolated from real bank accounts."""
from uuid import UUID
from sqlalchemy import select, or_
from database.models import PlatformMerchantSettings
from database.models.iveri import IVeriEnvironmentProfile
from database.models.iveri_payfac import IVeriPayfacCommissionDestination, IVeriPayfacProfile
from providers.iveri.environment_profiles import _decode
from .payfac_routing import _application


def _master_scope(db, merchant_id, application_id):
    master = db.scalar(select(PlatformMerchantSettings).where(
        PlatformMerchantSettings.active.is_(True)).with_for_update().execution_options(populate_existing=True))
    if master is None or master.merchant_id != merchant_id:
        raise ValueError("Registered active platform master required")
    _application(db, merchant_id, application_id)


def _current_profile(db, merchant_id, application_id):
    row = db.get(IVeriEnvironmentProfile, application_id, with_for_update=True, populate_existing=True)
    if row is None or row.environment != "sandbox" or row.state != "staged":
        raise ValueError("Staged master collection role required")
    profile = _decode(row, merchant_id)
    if profile.currency != "LSL" or "collections" not in profile.products:
        raise ValueError("Master collection role required")
    if db.scalar(select(IVeriPayfacProfile.application_id).where(
            IVeriPayfacProfile.master_application_id != application_id).limit(1)):
        raise ValueError("Different master collection role already registered")
    return row


def destination_payload(row):
    return dict(master_application_id=row.master_application_id,
        master_profile_version=row.master_profile_version, account_reference=row.account_reference, state=row.state,
        source="sandbox_rehearsal", bank_accounts_verified=False, provider_certified=False,
        split_approved=False, dispatch_enabled=False, posting_enabled=False,
        execution_authorized=False, live_enabled=False)


def get_destination(db, *, merchant_id, application_id):
    _master_scope(db, merchant_id, application_id)
    row = db.get(IVeriPayfacCommissionDestination, application_id, with_for_update=True, populate_existing=True)
    if row is None:
        raise ValueError("Commission destination unavailable")
    return row


def propose_destination(db, *, merchant_id, application_id, account_reference, actor_id):
    _master_scope(db, merchant_id, application_id)
    profile = _current_profile(db, merchant_id, application_id)
    ref = UUID(account_reference)
    if not ref.int or str(ref) != account_reference:
        raise ValueError("Nonzero canonical synthetic reference required")
    if db.scalar(select(IVeriPayfacCommissionDestination.master_application_id).limit(1)) is not None:
        raise ValueError("Commission destination already exists")
    if db.scalar(select(IVeriPayfacProfile.application_id).where(or_(
            IVeriPayfacProfile.settlement_reference == account_reference,
            IVeriPayfacProfile.funding_reference == account_reference)).limit(1)) is not None:
        raise ValueError("Reference already belongs to a company")
    row = IVeriPayfacCommissionDestination(master_application_id=application_id,
        master_profile_version=profile.version, account_reference=account_reference,
        proposed_by=actor_id, state="pending")
    db.add(row)
    db.flush()
    return row


def review_destination(db, *, merchant_id, application_id, actor_id):
    row = get_destination(db, merchant_id=merchant_id, application_id=application_id)
    profile = _current_profile(db, merchant_id, application_id)
    if row.state != "pending" or row.proposed_by == actor_id or row.master_profile_version != profile.version:
        raise ValueError("Independent review of current master role required")
    row.state, row.reviewed_by = "reviewed", actor_id
    db.flush()
    return row


def suspend_destination(db, *, merchant_id, application_id):
    row = get_destination(db, merchant_id=merchant_id, application_id=application_id)
    if row.state != "reviewed":
        raise ValueError("Reviewed commission destination required")
    row.state = "suspended"
    db.flush()
    return row


def reviewed_reference(db, *, application_id, profile_version):
    """Caller has already locked and validated current master routing."""
    row = db.get(IVeriPayfacCommissionDestination, application_id, with_for_update=True, populate_existing=True)
    if (row is None or row.state != "reviewed" or not row.reviewed_by
            or row.reviewed_by == row.proposed_by or row.master_profile_version != profile_version):
        return None
    return row.account_reference
