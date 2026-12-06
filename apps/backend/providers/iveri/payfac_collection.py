"""Offline composition only; callers must resolve reviewed profiles server-side."""
from dataclasses import replace
from .collection_planner import plan_scheduled_repayment
from .payfac import attach_submerchant, SubmerchantFixture


def plan_payfac_repayment(config, profile: SubmerchantFixture, mandate, repayment, **terms):
    """Preserve existing mandate and amount checks; never dispatch or post."""
    if (profile.merchant_id != repayment.merchant_id
            or profile.merchant_id != mandate.merchant_id
            or profile.rehearsal_enabled is not True or profile.suspended):
        raise ValueError("PayFac company scope unavailable")
    from uuid import UUID
    if UUID(profile.application_id) != UUID(config.test_application_id):
        raise ValueError("PayFac recurring application mismatch")
    decision = plan_scheduled_repayment(config, mandate, repayment, **terms)
    if decision.request is None:
        return decision
    return replace(decision, request=attach_submerchant(
        config, profile, merchant_id=repayment.merchant_id, request=decision.request))
