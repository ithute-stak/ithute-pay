"""Non-executable installment scheduling for retained sandbox token mandates.

Uses the existing unique consent/period index. Local holds have no collection
draft, payment intent, dispatch, financial reservation or ledger effect.
A caller must own the transaction; there is no automatic worker.
"""
from datetime import date
from calendar import monthrange
from sqlalchemy import select
from database.models import CardConsent,CardInstallment,PaymentToken
from . import iveri_sandbox_mandates as mandates
from . import iveri_sandbox_tokens as vault

PLANNED="sandbox_planned"
HELD="sandbox_held"
CANCELLED="sandbox_cancel"


def _payload(row):
    return {"id":row.id,"mandate_id":row.consent_id,"period":row.period,
        "due_on":row.due_on.isoformat(),"amount_minor":row.amount_minor,"currency":"LSL",
        "state":row.state,"version":row.version,"mandate_version":row.consent_version,
        "consent_verified":False,"balance_verified":False,"execution_authorized":False,
        "dispatch_enabled":False,"posting_enabled":False,"retry_authorized":False}


def _mandate(db, *, merchant_id,application_id,mandate_id,expected_profile_version,
             expected_mandate_version,today):
    if type(expected_mandate_version) is not int or type(today) is not date:
        raise ValueError("Invalid mandate revision or business date")
    candidate=db.scalar(select(CardConsent).join(PaymentToken,PaymentToken.id==CardConsent.token_id)
        .where(CardConsent.id==mandate_id,PaymentToken.application_id==application_id))
    if candidate is None:
        raise ValueError("Unavailable mandate")
    token,secret,profile=mandates._current_token(db,merchant_id=merchant_id,application_id=application_id,
        token_id=candidate.token_id,expected_profile_version=expected_profile_version,today=today)
    row=db.scalar(select(CardConsent).where(CardConsent.id==mandate_id,CardConsent.token_id==token.id)
        .with_for_update().execution_options(populate_existing=True))
    if (row is None or row.state!=mandates.STATE or row.version!=expected_mandate_version
            or row.token_version!=token.version or row.credential_revision!=token.credential_revision
            or row.currency!="LSL" or profile.currency!="LSL" or "recurring" not in profile.products
            or profile.max_amount_minor is None or row.ends_on<today):
        raise ValueError("Current sandbox mandate required")
    return row,secret,min(row.maximum_minor,profile.max_amount_minor,100000)


def _dates(row,today):
    # Exact calendar-day scheduling only. Missing days (e.g. Feb 31) are
    # skipped, never advanced or rolled forward; no backdated obligations.
    if not 0<=(row.ends_on-row.starts_on).days<=366:
        raise ValueError("Invalid bounded mandate term")
    if row.frequency=="once":
        return [row.starts_on] if row.starts_on>=today else []
    if row.frequency!="monthly":
        raise ValueError("Unsupported frequency")
    first=max(row.starts_on,today)
    year,month=first.year,first.month
    dates=[]
    while (year,month)<=(row.ends_on.year,row.ends_on.month):
        if row.starts_on.day<=monthrange(year,month)[1]:
            due=date(year,month,row.starts_on.day)
            if first<=due<=row.ends_on:
                dates.append(due)
        if month==12:
            year,month=year+1,1
        else:
            month+=1
        if len(dates)>13:
            raise ValueError("Schedule exceeds test bounds")
    return dates


def generate_schedule(db, *, merchant_id,application_id,mandate_id,expected_profile_version,
                      expected_mandate_version,amount_minor,today,confirm_synthetic_only):
    if confirm_synthetic_only is not True or type(amount_minor) is not int or amount_minor<1:
        raise ValueError("Explicit bounded synthetic plan required")
    row,secret,limit=_mandate(db,merchant_id=merchant_id,application_id=application_id,
        mandate_id=mandate_id,expected_profile_version=expected_profile_version,
        expected_mandate_version=expected_mandate_version,today=today)
    if amount_minor>limit:
        raise ValueError("Amount exceeds local mandate/profile limit")
    dates=_dates(row,today)
    if not dates:
        raise ValueError("No remaining exact scheduled dates")
    for due in dates:
        vault._validate_token(secret,due)
    # The mandate lock serializes competing plans on PostgreSQL.
    # Validate the whole set before writing. Preserve existing held/cancelled
    # periods as tombstones; a conflicting plan cannot overwrite them.
    existing={i.period:i for i in db.scalars(select(CardInstallment).where(
        CardInstallment.consent_id==row.id).with_for_update().execution_options(populate_existing=True)).all()}
    desired=[("once" if row.frequency=="once" else due.strftime("%Y-%m"),due) for due in dates]
    for period,due in desired:
        item=existing.get(period)
        if item is not None and (item.state not in (PLANNED,HELD,CANCELLED)
                or item.draft_id is not None or item.due_on!=due or item.amount_minor!=amount_minor
                or item.consent_version!=row.version):
            raise ValueError("Conflicting installment period")
    result=[]
    for period,due in desired:
        item=existing.get(period)
        if item is None:
            item=CardInstallment(consent_id=row.id,period=period,due_on=due,
                amount_minor=amount_minor,consent_version=row.version,state=PLANNED)
            db.add(item)
        result.append(item)
    db.flush()
    return [_payload(item) for item in result]


def _eligible_due(db, *, merchant_id,application_id,mandate_id,installment_id,
             expected_profile_version,expected_mandate_version,expected_version,today):
    if type(expected_version) is not int or expected_version<0:
        raise ValueError("Invalid installment version")
    row,secret,limit=_mandate(db,merchant_id=merchant_id,application_id=application_id,
        mandate_id=mandate_id,expected_profile_version=expected_profile_version,
        expected_mandate_version=expected_mandate_version,today=today)
    item=db.scalar(select(CardInstallment).where(CardInstallment.id==installment_id,
        CardInstallment.consent_id==row.id).with_for_update().execution_options(populate_existing=True))
    if (item is None or item.state!=PLANNED or item.version!=expected_version
            or item.draft_id is not None or item.consent_version!=row.version or item.due_on!=today
            or item.period!=("once" if row.frequency=="once" else today.strftime("%Y-%m"))
            or not 1<=item.amount_minor<=limit or today not in _dates(row,today)):
        raise ValueError("Installment not locally eligible or already held")
    vault._validate_token(secret,today)
    return item,limit


def hold_due(db, *, merchant_id,application_id,mandate_id,installment_id,
             expected_profile_version,expected_mandate_version,expected_version,today):
    item,_=_eligible_due(db,merchant_id=merchant_id,application_id=application_id,
        mandate_id=mandate_id,installment_id=installment_id,expected_profile_version=expected_profile_version,
        expected_mandate_version=expected_mandate_version,expected_version=expected_version,today=today)
    item.state=HELD;item.version+=1
    db.flush()
    return _payload(item)


def preview_repayment(db, *, merchant_id,application_id,mandate_id,installment_id,
                      expected_profile_version,expected_mandate_version,expected_version,today,
                      outstanding_minor,requested_minor,assume_partial_permission,confirm_synthetic_only):
    """Compute local bounds from an unheld installment and hypothetical debt.

    The operator's supplied balance is not a verified loan snapshot. The
    partial-permission assumption is not a stored mandate permission. The result
    is read-only and cannot become a payment instruction or reserve a period.
    """
    from providers.iveri.collection_planner import bounded_collection_amount
    if confirm_synthetic_only is not True:
        raise ValueError("Explicit hypothetical terms required")
    item,limit=_eligible_due(db,merchant_id=merchant_id,application_id=application_id,
        mandate_id=mandate_id,installment_id=installment_id,expected_profile_version=expected_profile_version,
        expected_mandate_version=expected_mandate_version,expected_version=expected_version,today=today)
    outcome,amount=bounded_collection_amount(requested_minor=requested_minor,
        outstanding_minor=outstanding_minor,installment_remaining_minor=item.amount_minor,
        mandate_remaining_minor=limit,transaction_limit_minor=limit,
        partial_amount_allowed=assume_partial_permission)
    return {**_payload(item),"outcome":outcome,"source":"hypothetical_lender_amount",
        "requested_minor":requested_minor,"outstanding_minor":outstanding_minor,
        "effective_limit_minor":limit,"proposed_minor":amount,
        "hypothetical_remaining_minor":outstanding_minor-amount,
        "assumed_partial_permission":assume_partial_permission,
        "debt_verified":False,"partial_permission_verified":False,"reservation_created":False}


def preview_stored_repayment(db, *, merchant_id,application_id,mandate_id,installment_id,
                             expected_profile_version,expected_mandate_version,expected_version,today,
                             loan_reference,expected_snapshot_version,expected_snapshot_fingerprint,
                             requested_minor,assume_partial_permission,confirm_synthetic_only):
    """Read-only calculation bound to the latest scoped test lender revision.

    All debt amounts come from the stored assertion. No claim of independently
    verified debt, actual consent, available funds or payment authority.
    """
    from database.models.collection import LoanRepaymentHold
    from services.lender_repayment_snapshots import _latest
    from providers.iveri.collection_planner import bounded_collection_amount
    if (confirm_synthetic_only is not True or type(expected_snapshot_version) is not int
            or expected_snapshot_version<1):
        raise ValueError("Explicit current synthetic revision required")
    # Existing profile scope takes the application lock before customer/token
    # and mandate locks, serializing with lender revision submission.
    item,limit=_eligible_due(db,merchant_id=merchant_id,application_id=application_id,
        mandate_id=mandate_id,installment_id=installment_id,expected_profile_version=expected_profile_version,
        expected_mandate_version=expected_mandate_version,expected_version=expected_version,today=today)
    customer_id=db.scalar(select(PaymentToken.customer_id).join(CardConsent,
        CardConsent.token_id==PaymentToken.id).where(CardConsent.id==item.consent_id,
        PaymentToken.application_id==application_id))
    snapshot=_latest(db,application_id,loan_reference)
    if (snapshot is None or snapshot.version!=expected_snapshot_version
            or snapshot.fingerprint!=expected_snapshot_fingerprint
            or snapshot.customer_id!=customer_id or snapshot.installment_reference!=item.id
            or snapshot.as_of!=today or snapshot.due_on!=today or snapshot.currency!="LSL"):
        raise ValueError("Current matching lender assertion required")
    if db.scalar(select(LoanRepaymentHold.id).where(LoanRepaymentHold.application_id==application_id,
            LoanRepaymentHold.loan_reference==loan_reference)) is not None:
        raise ValueError("Existing loan hold requires reconciliation")
    outcome,amount=bounded_collection_amount(requested_minor=requested_minor,
        outstanding_minor=snapshot.outstanding_minor,
        installment_remaining_minor=min(item.amount_minor,snapshot.installment_remaining_minor),
        mandate_remaining_minor=limit,transaction_limit_minor=limit,
        partial_amount_allowed=assume_partial_permission)
    return {**_payload(item),"outcome":outcome,"source":"authenticated_test_application_assertion",
        "snapshot_id":snapshot.id,"snapshot_version":snapshot.version,"snapshot_fingerprint":snapshot.fingerprint,
        "as_of":snapshot.as_of.isoformat(),"requested_minor":requested_minor,
        "outstanding_minor":snapshot.outstanding_minor,"installment_remaining_minor":snapshot.installment_remaining_minor,
        "effective_limit_minor":limit,"proposed_minor":amount,
        "hypothetical_remaining_minor":snapshot.outstanding_minor-amount,
        "assumed_partial_permission":assume_partial_permission,"debt_verified":False,
        "partial_permission_verified":False,"reservation_created":False}


def cancel_installment(db, *, merchant_id,application_id,mandate_id,installment_id,expected_version):
    # Local cancellation remains possible after token/profile/customer deactivation.
    if type(expected_version) is not int or expected_version<0:
        raise ValueError("Invalid installment version")
    candidate=db.scalar(select(CardConsent).join(PaymentToken,PaymentToken.id==CardConsent.token_id)
        .where(CardConsent.id==mandate_id,PaymentToken.application_id==application_id))
    if candidate is None:
        raise ValueError("Unavailable mandate")
    token=db.get(PaymentToken,candidate.token_id)
    vault._fixture_customer(db,merchant_id,application_id,token.customer_id,active=False)
    consent=db.scalar(select(CardConsent).where(CardConsent.id==mandate_id,
        CardConsent.token_id==token.id).with_for_update().execution_options(populate_existing=True))
    item=db.scalar(select(CardInstallment).where(CardInstallment.id==installment_id,
        CardInstallment.consent_id==mandate_id).with_for_update().execution_options(populate_existing=True))
    if (consent is None or consent.state not in (mandates.STATE,"revoked")
            or item is None or item.state not in (PLANNED,HELD) or item.version!=expected_version
            or item.draft_id is not None):
        raise ValueError("Unavailable sandbox installment or version conflict")
    item.state=CANCELLED;item.version+=1
    db.flush()
    return _payload(item)
