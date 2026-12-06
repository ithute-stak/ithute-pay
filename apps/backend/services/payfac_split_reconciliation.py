"""Match synthetic report amounts and destinations against frozen local evidence."""
from uuid import UUID
from sqlalchemy import select
from database.models.card_installment import CardInstallmentFeeSnapshot
from database.models.iveri_payfac import IVeriPayfacInstallmentRoute, IVeriPayfacSplitEvidence
from .payfac_routing import _application
from .payfac_settlement import preview_installment_settlement


def evidence_payload(row, route):
    return {
        "source": "sandbox_rehearsal", "state": "synthetic_match", "currency": "LSL",
        "installment_id": row.installment_id, "draft_id": route.draft_id,
        "application_id": route.application_id, "merchant_sub_id": route.sub_id,
        "report_reference": row.report_reference, "company_reference": row.company_reference,
        "commission_reference": row.commission_reference, "gross_minor": row.gross_minor,
        "provider_cost_minor": row.provider_cost_minor, "company_bank_minor": row.company_bank_minor,
        "platform_bank_minor": row.platform_bank_minor, "separate_commission_minor": 0,
        "settlement_model": "provider_direct", "candidate_direct_split_only": True,
        "bank_accounts_verified": False, "settlement_verified": False, "provider_certified": False,
        "split_approved": False, "invoice_authorized": False, "execution_authorized": False,
        "dispatch_enabled": False, "posting_enabled": False, "live_enabled": False,
    }


def _scoped_route(db, merchant_id, application_id, installment_id):
    _application(db, merchant_id, application_id)
    route = db.get(IVeriPayfacInstallmentRoute, installment_id, populate_existing=True)
    if route is None or route.application_id != application_id:
        raise ValueError("Scoped PayFac route unavailable")
    return route


def get_split_evidence(db, *, merchant_id, application_id, installment_id):
    route = _scoped_route(db, merchant_id, application_id, installment_id)
    row = db.get(IVeriPayfacSplitEvidence, installment_id, populate_existing=True)
    if row is None or row.master_application_id != route.initial_application_id:
        raise ValueError("Split evidence unavailable")
    return evidence_payload(row, route)


def reconcile_split_fixture(db, *, merchant_id, application_id, installment_id, report_reference,
        company_reference, commission_reference, merchant_sub_id, gross_minor, provider_cost_minor,
        company_bank_minor, platform_bank_minor, actor_id):
    """Require a pre-existing quote; reports cannot choose or create fee terms."""
    with db.begin_nested():
        route = _scoped_route(db, merchant_id, application_id, installment_id)
        fee = db.get(CardInstallmentFeeSnapshot, installment_id, populate_existing=True)
        if fee is None:
            raise ValueError("Frozen fee quote required")
        preview = preview_installment_settlement(db, merchant_id=merchant_id, application_id=application_id,
            installment_id=installment_id, provider_cost_minor=fee.provider_cost_minor)
        expected = preview["candidate_direct_split"]
        report_id = UUID(report_reference)
        if (not report_id.int or str(report_id) != report_reference
                or preview["commission_account_reference"] is None
                or company_reference != preview["company_settlement_reference"]
                or commission_reference != preview["commission_account_reference"]
                or company_reference == commission_reference or merchant_sub_id != route.sub_id
                or any(type(v) is not int for v in (gross_minor, provider_cost_minor, company_bank_minor, platform_bank_minor))
                or (gross_minor, provider_cost_minor, company_bank_minor, platform_bank_minor) != (
                    preview["gross_minor"], expected["provider_cost_minor"], expected["company_bank_minor"],
                    expected["platform_bank_minor"])):
            raise ValueError("Synthetic split report does not match frozen allocation and reviewed destinations")
        fields = dict(fee_installment_id=installment_id, master_application_id=route.initial_application_id,
            report_reference=report_reference, company_reference=company_reference,
            commission_reference=commission_reference, gross_minor=gross_minor, provider_cost_minor=provider_cost_minor,
            company_bank_minor=company_bank_minor, platform_bank_minor=platform_bank_minor)
        row = db.get(IVeriPayfacSplitEvidence, installment_id, populate_existing=True)
        if row is not None:
            if any(getattr(row, key) != value for key, value in fields.items()):
                raise ValueError("Conflicting split report already recorded")
            return evidence_payload(row, route), False
        if db.scalar(select(IVeriPayfacSplitEvidence.installment_id).where(
                IVeriPayfacSplitEvidence.report_reference == report_reference)) is not None:
            raise ValueError("Synthetic report reference already recorded")
        row = IVeriPayfacSplitEvidence(installment_id=installment_id, reported_by=actor_id, **fields)
        db.add(row)
        db.flush()
        return evidence_payload(row, route), True
