"""Offline disbursement preparation only. No bank commands or account balances.

The caller provides an authenticated platform actor or a dedicated test API
key ID and tenant scope, and owns the transaction. Review is platform-admin
only at the router boundary. Collection credentials alone do not authorize
submissions. All references and costs are synthetic.
"""
from uuid import UUID
from sqlalchemy import or_, select

from database.models.iveri_payfac import (
    IVeriPayfacBeneficiary, IVeriPayfacCommissionDestination, IVeriPayfacDisbursement, IVeriPayfacProfile,
)
from .payfac_routing import _application, _owned, _master, PayfacRouteError

MAX_MINOR = 9999999999


def _uuid(value):
    ref = UUID(value)
    if not ref.int or str(ref) != value:
        raise ValueError("Canonical nonzero synthetic UUID required")
    return value


def _amount(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError("Invalid synthetic disbursement amount")
    return value


def _validate_destination_reference(db, borrower_reference):
    _uuid(borrower_reference)
    if db.scalar(select(IVeriPayfacProfile.application_id).where(or_(
            IVeriPayfacProfile.funding_reference == borrower_reference,
            IVeriPayfacProfile.settlement_reference == borrower_reference)).limit(1)) is not None:
        raise ValueError("Synthetic borrower must not be a company account")
    if db.scalar(select(IVeriPayfacCommissionDestination.master_application_id).where(
            IVeriPayfacCommissionDestination.account_reference == borrower_reference).limit(1)) is not None:
        raise ValueError("Synthetic borrower must not be the platform account")


def require_unused_company_references(db, references):
    """Prevent account-role collisions in the reverse registration order.

    Callers hold the registered platform master lock before running this
    check, as do borrower/disbursement/beneficiary proposals. Include pending
    and suspended records: their reserved identities must not be reassigned.
    """
    refs = tuple(references)
    if db.scalar(select(IVeriPayfacDisbursement.application_id).where(
            IVeriPayfacDisbursement.borrower_reference.in_(refs)).limit(1)) is not None:
        raise ValueError("Synthetic account reference already reserved")
    if db.scalar(select(IVeriPayfacBeneficiary.application_id).where(or_(
            IVeriPayfacBeneficiary.borrower_reference.in_(refs),
            IVeriPayfacBeneficiary.account_reference.in_(refs))).limit(1)) is not None:
        raise ValueError("Synthetic account reference already reserved")


def _route(db, merchant_id, application_id, borrower_reference):
    app, row = _owned(db, merchant_id, application_id)
    master, _ = _master(db, row.master_application_id, app)
    if (row.state != "reviewed" or not row.reviewed_by or row.proposed_by == row.reviewed_by
            or master.version != row.master_profile_version or not row.sub_id.startswith("TEST-")):
        raise ValueError("Current reviewed sandbox company required")
    _uuid(row.funding_reference)
    _validate_destination_reference(db, borrower_reference)
    return dict(application_id=application_id, master_application_id=row.master_application_id,
        master_profile_version=master.version, sub_id=row.sub_id, funding_reference=row.funding_reference)


def _terms(principal_minor, commission_bps, provider_cost_minor):
    principal = _amount(principal_minor, 1, MAX_MINOR)
    bps = _amount(commission_bps, 0, 10000)
    cost = _amount(provider_cost_minor, 0, MAX_MINOR)
    # Exact half-up rounding, integer LSL minor units. Borrower receives principal.
    commission = (principal * bps + 5000) // 10000
    return dict(principal_minor=principal, commission_bps=bps, commission_minor=commission,
        provider_cost_minor=cost, lender_debit_minor=principal + commission + cost)


def payload(row):
    return dict(merchant_id=row.merchant_id, application_id=row.application_id,
        loan_reference=row.loan_reference, borrower_reference=row.borrower_reference,
        master_application_id=row.master_application_id, master_profile_version=row.master_profile_version,
        sub_id=row.sub_id, funding_reference=row.funding_reference, principal_minor=row.principal_minor,
        borrower_credit_minor=row.principal_minor, commission_bps=row.commission_bps,
        commission_minor=row.commission_minor, provider_cost_minor=row.provider_cost_minor,
        lender_debit_minor=row.lender_debit_minor, currency="LSL", state=row.state,
        funds_flow="company_direct_to_borrower", commission_model="separate_charge_candidate",
        source="sandbox_rehearsal", bank_accounts_verified=False, funds_verified=False,
        provider_certified=False, bank_disbursement_approved=False, dispatch_enabled=False,
        posting_enabled=False, execution_authorized=False, live_enabled=False)


def retrieve(db, *, merchant_id, application_id, loan_reference, lock=False):
    _application(db, merchant_id, application_id)
    _uuid(loan_reference)
    row = db.get(IVeriPayfacDisbursement, (merchant_id, loan_reference),
                 with_for_update=lock, populate_existing=True)
    if row is None or row.application_id != application_id:
        raise PayfacRouteError(404, "Scoped disbursement fixture unavailable")
    return row


def propose(db, *, merchant_id, application_id, loan_reference, borrower_reference,
            principal_minor, commission_bps, provider_cost_minor, actor_id):
    _uuid(loan_reference)
    _uuid(borrower_reference)
    _uuid(actor_id)
    values = dict(borrower_reference=borrower_reference,
        **_route(db, merchant_id, application_id, borrower_reference),
        **_terms(principal_minor, commission_bps, provider_cost_minor))
    existing = db.get(IVeriPayfacDisbursement, (merchant_id, loan_reference),
                      with_for_update=True, populate_existing=True)
    if existing is not None:
        if any(getattr(existing, k) != v for k, v in values.items()):
            raise ValueError("Conflicting scoped loan instruction")
        return existing, False
    row = IVeriPayfacDisbursement(merchant_id=merchant_id, loan_reference=loan_reference,
        proposed_by=actor_id, state="pending", **values)
    db.add(row)
    db.flush()
    return row, True


def review(db, *, merchant_id, application_id, loan_reference, actor_id):
    _uuid(actor_id)
    # Lock the company route before the instruction, consistent with proposal.
    row = retrieve(db, merchant_id=merchant_id, application_id=application_id,
                   loan_reference=loan_reference)
    route = _route(db, merchant_id, application_id, row.borrower_reference)
    row = retrieve(db, merchant_id=merchant_id, application_id=application_id,
                   loan_reference=loan_reference, lock=True)
    terms = _terms(row.principal_minor, row.commission_bps, row.provider_cost_minor)
    if (row.state != "pending" or row.proposed_by == actor_id
            or any(getattr(row, k) != v for k, v in {**route, **terms}.items())):
        raise ValueError("Independent review of current frozen instruction required")
    row.state, row.reviewed_by = "reviewed", actor_id
    db.flush()
    return row
