"""Synthetic beneficiary registration and fail-closed offline readiness.

No real bank details, bank verification, funds reservation or provider calls.
The authenticated caller owns the transaction. A positive readiness result is
only a rehearsal match, never an execution authorization.
"""
from sqlalchemy import select
from database.base import utcnow
from database.models.iveri_payfac import IVeriPayfacBeneficiary, IVeriPayfacBeneficiaryHistory
from . import payfac_disbursement as disbursement
from .payfac_routing import _application, PayfacRouteError


def _route(db, merchant_id, application_id, borrower_reference, account_reference):
    disbursement._uuid(borrower_reference)
    if borrower_reference == account_reference:
        raise ValueError("Distinct synthetic borrower and account references required")
    route = disbursement._route(db, merchant_id, application_id, borrower_reference)
    disbursement._validate_destination_reference(db, account_reference)
    return route


def _matches(row, route):
    return all(getattr(row, key) == value for key, value in route.items())


def payload(row):
    return dict(application_id=row.application_id, borrower_reference=row.borrower_reference,
        account_reference=row.account_reference, master_application_id=row.master_application_id,
        master_profile_version=row.master_profile_version, funding_reference=row.funding_reference,
        sub_id=row.sub_id, state=row.state, source="sandbox_rehearsal",
        bank_accounts_verified=False, beneficiary_verified=False, provider_certified=False,
        dispatch_enabled=False, posting_enabled=False, execution_authorized=False, live_enabled=False)


def retrieve(db, *, merchant_id, application_id, borrower_reference, lock=False):
    _application(db, merchant_id, application_id)
    disbursement._uuid(borrower_reference)
    row = db.get(IVeriPayfacBeneficiary, (application_id, borrower_reference),
                 with_for_update=lock, populate_existing=True)
    if row is None:
        raise PayfacRouteError(404, "Scoped synthetic beneficiary unavailable")
    return row


def propose(db, *, merchant_id, application_id, borrower_reference, account_reference, actor_id):
    disbursement._uuid(actor_id)
    route = _route(db, merchant_id, application_id, borrower_reference, account_reference)
    row = db.get(IVeriPayfacBeneficiary, (application_id, borrower_reference),
                 with_for_update=True, populate_existing=True)
    if row is not None:
        if row.state == "suspended" or row.account_reference != account_reference or not _matches(row, route):
            raise ValueError("Conflicting or suspended synthetic beneficiary")
        return row, False
    if db.scalar(select(IVeriPayfacBeneficiary.application_id).where(
            IVeriPayfacBeneficiary.account_reference == account_reference).limit(1)) is not None:
        raise ValueError("Synthetic account already registered")
    row = IVeriPayfacBeneficiary(borrower_reference=borrower_reference, account_reference=account_reference,
        proposed_by=actor_id, state="pending", **route)
    db.add(row)
    db.flush()
    return row, True


def renew(db, *, merchant_id, application_id, borrower_reference, actor_id,
          expected_previous_version, expected_master_profile_version):
    """Preserve the same borrower, account, company and funding route."""
    disbursement._uuid(actor_id)
    scope = dict(merchant_id=merchant_id, application_id=application_id, borrower_reference=borrower_reference)
    snapshot = retrieve(db, **scope)
    account = snapshot.account_reference
    route = _route(db, **scope, account_reference=account)
    row = retrieve(db, **scope, lock=True)
    old, new = row.master_profile_version, expected_master_profile_version
    if (row.state not in ("pending", "reviewed") or row.suspended_by is not None
            or row.account_reference != account or old != expected_previous_version
            or new <= old or route["master_profile_version"] != new
            or not _matches(row, {**route, "master_profile_version": old})):
        raise ValueError("Same active beneficiary and newer reviewed company version required")
    db.add(IVeriPayfacBeneficiaryHistory(application_id=application_id, borrower_reference=borrower_reference,
        master_profile_version=old, replacement_profile_version=new, account_reference=account,
        master_application_id=row.master_application_id, sub_id=row.sub_id, funding_reference=row.funding_reference,
        state=row.state, proposed_by=row.proposed_by, reviewed_by=row.reviewed_by, superseded_by=actor_id,
        original_created_at=row.created_at, original_updated_at=row.updated_at))
    row.master_profile_version = new
    row.state, row.proposed_by, row.reviewed_by = "pending", actor_id, None
    row.created_at = utcnow()
    db.flush()
    return row


def history(db, *, merchant_id, application_id, borrower_reference, before_version, limit):
    retrieve(db, merchant_id=merchant_id, application_id=application_id, borrower_reference=borrower_reference)
    cls = IVeriPayfacBeneficiaryHistory
    query = select(cls).where(cls.application_id == application_id, cls.borrower_reference == borrower_reference)
    if before_version is not None:
        query = query.where(cls.master_profile_version < before_version)
    rows = db.scalars(query.order_by(cls.master_profile_version.desc()).limit(limit + 1)).all()
    return {"application_id": application_id, "borrower_reference": borrower_reference,
        "source": "sandbox_rehearsal",
        "history": [{**payload(item), "replacement_profile_version": item.replacement_profile_version,
            "proposed_by": item.proposed_by, "reviewed_by": item.reviewed_by,
            "superseded_by": item.superseded_by, "original_created_at": item.original_created_at.isoformat(),
            "original_updated_at": item.original_updated_at.isoformat()} for item in rows[:limit]],
        "next_before_version": rows[limit - 1].master_profile_version if len(rows) > limit else None,
        "bank_accounts_verified": False, "beneficiary_verified": False, "provider_certified": False,
        "execution_authorized": False, "dispatch_enabled": False, "posting_enabled": False, "live_enabled": False}


def review(db, *, merchant_id, application_id, borrower_reference, actor_id,
           expected_master_profile_version=None):
    disbursement._uuid(actor_id)
    scope = dict(merchant_id=merchant_id, application_id=application_id, borrower_reference=borrower_reference)
    snapshot = retrieve(db, **scope)
    account = snapshot.account_reference
    route = _route(db, **scope, account_reference=account)
    row = retrieve(db, **scope, lock=True)
    if (row.state != "pending" or row.proposed_by == actor_id
            or row.account_reference != account or not _matches(row, route)):
        raise ValueError("Independent review of current synthetic beneficiary required")
    cls = IVeriPayfacBeneficiaryHistory
    renewed = db.scalar(select(cls.application_id).where(cls.application_id == application_id,
        cls.borrower_reference == borrower_reference).limit(1))
    if ((expected_master_profile_version is None and renewed is not None)
            or (expected_master_profile_version is not None
                and expected_master_profile_version != row.master_profile_version)):
        raise ValueError("Explicit current master version required for renewal review")
    row.state, row.reviewed_by = "reviewed", actor_id
    db.flush()
    return row


def suspend(db, *, merchant_id, application_id, borrower_reference, actor_id):
    disbursement._uuid(actor_id)
    row = retrieve(db, merchant_id=merchant_id, application_id=application_id,
                   borrower_reference=borrower_reference, lock=True)
    if row.state not in ("pending", "reviewed"):
        raise ValueError("Active synthetic beneficiary required")
    row.state, row.suspended_by = "suspended", actor_id
    db.flush()
    return row


def readiness(db, *, merchant_id, application_id, loan_reference):
    scope = dict(merchant_id=merchant_id, application_id=application_id, loan_reference=loan_reference)
    row = disbursement.retrieve(db, **scope)
    borrower = row.borrower_reference
    result = disbursement.payload(row)
    result.update(rehearsal_ready=False, readiness_reason="instruction_not_reviewed",
                  beneficiary_account_reference=None, beneficiary_verified=False)
    if row.state != "reviewed" or not row.reviewed_by or row.reviewed_by == row.proposed_by:
        return result
    try:
        beneficiary_scope = dict(merchant_id=merchant_id, application_id=application_id, borrower_reference=borrower)
        # Lock company/master first, then the beneficiary, then the loan.
        route = disbursement._route(db, **beneficiary_scope)
        try:
            beneficiary = retrieve(db, **beneficiary_scope, lock=True)
        except PayfacRouteError as exc:
            if exc.status_code != 404:
                raise
            result["readiness_reason"] = "beneficiary_missing"
            return result
        if beneficiary.state != "reviewed" or not beneficiary.reviewed_by or beneficiary.reviewed_by == beneficiary.proposed_by:
            result["readiness_reason"] = "beneficiary_not_reviewed"
            return result
        account = beneficiary.account_reference
        if account == borrower:
            raise ValueError("Distinct synthetic account required")
        disbursement._validate_destination_reference(db, account)
        row = disbursement.retrieve(db, **scope, lock=True)
        terms = disbursement._terms(row.principal_minor, row.commission_bps, row.provider_cost_minor)
        if (row.borrower_reference != borrower or row.state != "reviewed"
                or not row.reviewed_by or row.reviewed_by == row.proposed_by
                or not _matches(beneficiary, route) or not _matches(row, {**route, **terms})):
            raise ValueError("Frozen instruction or beneficiary route changed")
    except ValueError:
        result["readiness_reason"] = "route_unavailable"
        return result
    result = disbursement.payload(row)
    result.update(rehearsal_ready=True, readiness_reason="synthetic_match",
                  beneficiary_account_reference=account, beneficiary_verified=False)
    return result
