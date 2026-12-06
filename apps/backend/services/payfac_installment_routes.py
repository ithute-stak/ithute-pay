"""Immutable PayFac identity for local fixture installment reservations.

No provider request or master-bound token is created. The existing token
registry remains scoped to the tenant application's own fixture credentials.
"""
from sqlalchemy import select
from database.models.iveri_payfac import IVeriPayfacProfile, IVeriPayfacInstallmentRoute
from .payfac_routing import resolve_recurring_route


def resolve_installment_route(db, *, merchant_id, application_id):
    # An application with no PayFac registration keeps its existing behavior.
    # A registered but ineligible company must not silently fall back.
    if db.scalar(select(IVeriPayfacProfile.application_id).where(
            IVeriPayfacProfile.application_id == application_id)) is None:
        return None
    return resolve_recurring_route(db, merchant_id=merchant_id, application_id=application_id)


def record_installment_route(db, *, route, installment, draft):
    if (installment.draft_id != draft.id or installment.state != "reserved"
            or draft.application_id != route.application_id or draft.provider != "iveri"
            or draft.payment_method != "card" or draft.state != "draft"
            or draft.currency != "LSL" or draft.amount_minor != installment.amount_minor):
        raise ValueError("Unavailable scoped installment reservation")
    if db.get(IVeriPayfacInstallmentRoute, installment.id) is not None:
        raise ValueError("Installment already has PayFac routing evidence")
    evidence = IVeriPayfacInstallmentRoute(
        installment_id=installment.id, draft_id=draft.id, application_id=route.application_id,
        initial_application_id=route.profile.master_application_id,
        recurring_application_id=route.mapping.recurring_application_id,
        initial_profile_version=route.profile.master_profile_version,
        recurring_profile_version=route.mapping.recurring_profile_version,
        sub_id=route.fixture.sub_id, settlement_model="provider_direct")
    db.add(evidence)
    return evidence


def route_payload(row):
    return {"source":"offline_fixture","merchant_sub_id":row.sub_id,
        "settlement_model":row.settlement_model,"route_snapshot_only":True,
        "token_chain_verified":False,"provider_certified":False,"execution_authorized":False,
        "dispatch_enabled":False,"posting_enabled":False,"live_enabled":False}
