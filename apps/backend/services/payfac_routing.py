"""Resolve reviewed sandbox PayFac routes from trusted application scope.

The caller owns authorization and the database transaction. No network calls,
credentials returned to clients, or fallback to an unrelated company.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import UUID
from sqlalchemy import select
from database.models import Application, Merchant, PlatformMerchantSettings, TenantMerchantContract
from database.models.iveri import IVeriEnvironmentProfile
from database.models.iveri_payfac import IVeriPayfacProfile, IVeriPayfacRecurringMapping
from providers.iveri.config import IVeriTestConfig
from providers.iveri.environment_profiles import _decode
from providers.iveri.payfac import SubmerchantFixture, attach_submerchant, FIELDS
from providers.iveri.contracts import test_envelope
from providers.iveri.payfac_collection import plan_payfac_repayment


class PayfacRouteError(ValueError):
    def __init__(self, status_code, detail):
        super().__init__(detail)
        self.status_code = status_code

def _application(db, merchant_id, application_id):
    result = db.scalar(select(Application).join(Merchant, Application.merchant_id == Merchant.id)
        .where(Application.id == application_id, Application.merchant_id == merchant_id,
               Application.environment == "test", Application.status == "active",
               Merchant.status == "active"))
    if result is None:
        raise PayfacRouteError(404, "Active test company application unavailable")
    return result


def _utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _require_current_tenant_contract(db, master, tenant_application):
    """Honor an enrolled company's existing contract for every new route.

    Older standalone test applications without a contract retain the existing
    offline-only behavior. Historical reads use _owned/_application instead.
    """
    contract = db.scalar(select(TenantMerchantContract).where(
        TenantMerchantContract.tenant_merchant_id == tenant_application.merchant_id
    ).with_for_update().execution_options(populate_existing=True))
    if contract is None:
        return
    now = datetime.now(timezone.utc)
    if (
        contract.master_merchant_id != master.merchant_id
        or contract.status != "approved"
        or contract.kyc_status != "verified"
        or contract.custody_mode != "own_shortcode"
        or (contract.effective_at is not None and _utc(contract.effective_at) > now)
        or (contract.expires_at is not None and _utc(contract.expires_at) <= now)
    ):
        raise PayfacRouteError(409, "Current eligible tenant contract required")


def _master(db, master_application_id, tenant_application, *, product="collections"):
    # A single registered platform master; serialize all PayFac registrations.
    master = db.scalar(select(PlatformMerchantSettings)
        .where(PlatformMerchantSettings.active.is_(True)).with_for_update())
    if master is None or master.merchant_id == tenant_application.merchant_id:
        raise PayfacRouteError(409, "Distinct registered platform master required")
    _require_current_tenant_contract(db, master, tenant_application)
    app = _application(db, master.merchant_id, master_application_id)
    row = db.get(IVeriEnvironmentProfile, app.id, with_for_update=True, populate_existing=True)
    if row is None or row.environment != "sandbox" or row.state != "staged":
        raise PayfacRouteError(409, "Staged master sandbox credentials required")
    try:
        profile = _decode(row, master.merchant_id)
        if profile.currency != "LSL" or product not in profile.products:
            raise ValueError("Master collection configuration required")
        config = IVeriTestConfig(str(profile.certificate_id), str(profile.provider_application_id))
    except ValueError:
        raise PayfacRouteError(409, "Master sandbox profile unavailable") from None
    return row, config


def _fixture(row, merchant_id, config):
    return SubmerchantFixture(merchant_id, config.test_application_id, row.sub_id, row.name,
        row.city, row.region, row.postal_code, row.address, row.category_code,
        rehearsal_enabled=row.state == "reviewed", suspended=row.state == "suspended")


def _owned(db, merchant_id, application_id):
    app = _application(db, merchant_id, application_id)
    row = db.get(IVeriPayfacProfile, app.id, with_for_update=True, populate_existing=True)
    if row is None:
        raise PayfacRouteError(404, "PayFac profile unavailable")
    return app, row


def _validate_mapping(db, app, profile, recurring_id, recurring_version):
    # The existing master application is the initial role. Both roles must
    # belong to the current registered master and have current staged credentials.
    initial, initial_config = _master(db, profile.master_application_id, app)
    if (profile.state != "reviewed" or not profile.reviewed_by
            or profile.reviewed_by == profile.proposed_by
            or initial.version != profile.master_profile_version):
        raise PayfacRouteError(409, "Current reviewed company profile required")
    if recurring_id == profile.master_application_id or recurring_id == profile.application_id:
        raise PayfacRouteError(409, "Separate recurring master application required")
    recurring, config = _master(db, recurring_id, app, product="recurring")
    if (recurring.version != recurring_version or
            UUID(config.test_application_id) == UUID(initial_config.test_application_id)):
        raise PayfacRouteError(409, "Distinct current recurring credentials required")
    return initial_config, config


def _owned_mapping(db, merchant_id, application_id):
    app, profile = _owned(db, merchant_id, application_id)
    mapping = db.get(IVeriPayfacRecurringMapping, profile.application_id,
                     with_for_update=True, populate_existing=True)
    if mapping is None:
        raise PayfacRouteError(404, "Recurring mapping unavailable")
    return app, profile, mapping


@dataclass(frozen=True)
class RecurringRoute:
    """Internal, ephemeral route. Do not serialize or cache credentials."""
    merchant_id: str
    application_id: str
    profile: IVeriPayfacProfile = field(repr=False)
    mapping: IVeriPayfacRecurringMapping = field(repr=False)
    initial_config: IVeriTestConfig = field(repr=False)
    recurring_config: IVeriTestConfig = field(repr=False)
    fixture: SubmerchantFixture = field(repr=False)

    def merchant_fields(self):
        config = self.recurring_config
        envelope = test_envelope(config.certificate_id, config.test_application_id, "Debit", {})
        request = attach_submerchant(config, self.fixture, merchant_id=self.merchant_id, request=envelope)
        return {key: request["Transaction"][key] for key in FIELDS}


def resolve_recurring_route(db, *, merchant_id: str, application_id: str) -> RecurringRoute:
    """Resolve only from the exact authenticated (or stored worker) application.

    Missing or stale configuration fails closed. A returned route is just a
    rehearsal snapshot; re-resolve on every use in the caller's transaction.
    """
    app, profile, mapping = _owned_mapping(db, merchant_id, application_id)
    if not mapping.reviewed_by or mapping.reviewed_by == mapping.proposed_by:
        raise PayfacRouteError(409, "Reviewed recurring mapping required")
    initial, recurring = _validate_mapping(db, app, profile, mapping.recurring_application_id,
                                          mapping.recurring_profile_version)
    try:
        fixture = _fixture(profile, merchant_id, recurring)
        if not fixture.sub_id.startswith("TEST-"):
            raise ValueError("Synthetic submerchant required")
        route = RecurringRoute(merchant_id, application_id, profile, mapping, initial, recurring, fixture)
        route.merchant_fields()
    except ValueError:
        raise PayfacRouteError(409, "Recurring PayFac route unavailable") from None
    return route


def plan_scoped_payfac_repayment(db, *, merchant_id, application_id, mandate, repayment, **terms):
    """Compose only synthetic fixtures; never load or dispatch real tokens.

    The caller must obtain mandate/repayment from trusted tenant-scoped storage
    before any future scheduler integration. Both provider application IDs
    must match the current reviewed roles, even for a blocked repayment.
    """
    from providers.iveri.recurring import MandateFixture
    from providers.iveri.collection_planner import RepaymentFixture
    if type(mandate) is not MandateFixture or type(repayment) is not RepaymentFixture:
        raise ValueError("Validated offline fixtures required")
    route = resolve_recurring_route(db, merchant_id=merchant_id, application_id=application_id)
    if (mandate.merchant_id != merchant_id or repayment.merchant_id != merchant_id
            or UUID(mandate.initial_application_id) != UUID(route.initial_config.test_application_id)
            or UUID(mandate.recurring_application_id) != UUID(route.recurring_config.test_application_id)):
        raise ValueError("Mandate outside reviewed company application roles")
    return plan_payfac_repayment(route.recurring_config, route.fixture, mandate, repayment, **terms)
