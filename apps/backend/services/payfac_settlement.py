"""Local Model A settlement alternatives, never bank instructions or postings."""
from database.models import CardInstallment, CollectionDraft
from database.models.iveri_payfac import IVeriPayfacInstallmentRoute
from .card_installment_fees import freeze_installment_fee
from .payfac_routing import resolve_recurring_route
from .payfac_commission import reviewed_reference


def settlement_alternatives(gross, cost, commission):
    """All values are integer LSL cents; alternatives must never be combined."""
    if (any(type(value) is not int for value in (gross, cost, commission))
            or gross <= 0 or cost < 0 or commission < 0 or cost + commission > gross):
        raise ValueError("Invalid settlement allocation")
    return {
        "default_separate_invoice": {
            "company_bank_minor": gross - cost,
            "provider_cost_minor": cost,
            "platform_bank_minor": 0,
            "illustrative_separate_commission_minor": commission,
            "company_net_after_commission_minor": gross - cost - commission,
        },
        "candidate_direct_split": {
            "company_bank_minor": gross - cost - commission,
            "provider_cost_minor": cost,
            "platform_bank_minor": commission,
            "illustrative_separate_commission_minor": 0,
            "company_net_after_commission_minor": gross - cost - commission,
        },
    }


def preview_installment_settlement(db, *, merchant_id, application_id, installment_id,
                                   provider_cost_minor):
    """Freeze/reuse the existing fee quote and validate its immutable company route.

    Caller owns commit. A failed route check rolls back a newly frozen quote.
    This does not select the candidate for execution or create an invoice.
    """
    with db.begin_nested():
        fee = freeze_installment_fee(db, merchant_id=merchant_id, application_id=application_id,
            installment_id=installment_id, provider_cost_minor=provider_cost_minor)
        item = db.get(CardInstallment, installment_id, populate_existing=True)
        draft = db.get(CollectionDraft, fee.draft_id, populate_existing=True)
        evidence = db.get(IVeriPayfacInstallmentRoute, installment_id, populate_existing=True)
        if (item is None or draft is None or item.state != "reserved" or draft.state != "draft"
                or evidence is None or evidence.application_id != application_id
                or evidence.draft_id != fee.draft_id or evidence.draft_id != item.draft_id
                or evidence.settlement_model != "provider_direct"):
            raise ValueError("Current PayFac reservation required")
        route = resolve_recurring_route(db, merchant_id=merchant_id, application_id=application_id)
        profile, mapping = route.profile, route.mapping
        if (evidence.initial_application_id != profile.master_application_id
                or evidence.initial_profile_version != profile.master_profile_version
                or evidence.recurring_application_id != mapping.recurring_application_id
                or evidence.recurring_profile_version != mapping.recurring_profile_version
                or evidence.sub_id != profile.sub_id):
            raise ValueError("PayFac reservation route changed")
        return {
            "source": "sandbox_rehearsal", "currency": "LSL",
            "merchant_id": merchant_id, "application_id": application_id,
            "installment_id": installment_id, "draft_id": fee.draft_id,
            "merchant_sub_id": evidence.sub_id,
            "settlement_model": "provider_direct",
            "company_settlement_reference": profile.settlement_reference,
            "commission_destination_role": "platform_master",
            "commission_account_reference": reviewed_reference(db, application_id=evidence.initial_application_id,
                profile_version=evidence.initial_profile_version),
            "operation": fee.operation, "gross_minor": fee.principal_minor,
            "provider_cost_minor": fee.provider_cost_minor,
            "commission_minor": fee.commission_minor, "commission_rate": fee.rate,
            "agreement_id": fee.agreement_id, "agreement_version": fee.agreement_version,
            **settlement_alternatives(fee.principal_minor, fee.provider_cost_minor, fee.commission_minor),
            "alternatives_mutually_exclusive": True,
            "bank_accounts_verified": False, "provider_certified": False,
            "split_approved": False, "dispatch_enabled": False,
            "posting_enabled": False, "invoice_authorized": False,
            "execution_authorized": False, "live_enabled": False,
        }
