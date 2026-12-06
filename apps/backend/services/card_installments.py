"""Local schedule rehearsal, never a payment authorization or background worker."""
from datetime import date
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from database.models import CardConsent, CardInstallment, PaymentToken, CollectionDraft
from .payment_tokens import resolve_fixture, _customer
from .card_consents import inspect_consent_fixture
from database.models.collection import LoanRepaymentHold
from .payfac_installment_routes import resolve_installment_route, record_installment_route


def plan_installment(db, *, merchant_id, application_id, customer_id, consent_id, due_on, amount_minor):
    if type(due_on) is not date or type(amount_minor) is not int or amount_minor<=0:
        raise ValueError("Invalid installment terms")
    token=db.scalar(select(PaymentToken).join(CardConsent,CardConsent.token_id==PaymentToken.id).where(
        CardConsent.id==consent_id,PaymentToken.application_id==application_id,
        PaymentToken.customer_id==customer_id))
    if token is None:
        raise ValueError("Unavailable scoped consent")
    resolve_fixture(db,merchant_id=merchant_id,application_id=application_id,
                    customer_id=customer_id,public_token=token.public_token)
    consent=db.scalar(select(CardConsent).where(CardConsent.id==consent_id,
        CardConsent.token_id==token.id).with_for_update().execution_options(populate_existing=True))
    if (consent is None or consent.state!="fixture" or consent.token_version!=token.version
            or consent.credential_revision!=token.credential_revision
            or not consent.starts_on<=due_on<=consent.ends_on or amount_minor>consent.maximum_minor):
        raise ValueError("Installment outside consent terms")
    # Explicit dates only. One reservation per calendar month or one per one-off consent.
    # No implicit day-of-month rollover policy or real cardholder schedule verification.
    period="once" if consent.frequency=="once" else due_on.strftime("%Y-%m")
    lookup=select(CardInstallment).where(CardInstallment.consent_id==consent.id,
        CardInstallment.period==period)
    row=db.scalar(lookup)
    if row is None:
        try:
            with db.begin_nested():
                row=CardInstallment(consent_id=consent.id,period=period,due_on=due_on,
                    amount_minor=amount_minor,consent_version=consent.version)
                db.add(row);db.flush()
        except IntegrityError:
            row=db.scalar(lookup)
            if row is None:
                raise ValueError("Installment conflict") from None
    if (row.due_on!=due_on or row.amount_minor!=amount_minor or row.consent_version!=consent.version):
        raise ValueError("Conflicting installment period")
    return row


def reserve_installment(db, *, merchant_id, application_id, installment_id, draft_id, today, expected_version):
    if type(today) is not date or type(expected_version) is not int or expected_version<0:
        raise ValueError("Invalid reservation terms")
    row=db.get(CardInstallment,installment_id)
    if row is None:
        raise ValueError("Unavailable installment")
    initial_consent_id,initial_due_on=row.consent_id,row.due_on
    inspection=inspect_consent_fixture(db,merchant_id=merchant_id,application_id=application_id,
        draft_id=draft_id,consent_id=initial_consent_id,due_on=initial_due_on)
    draft=db.get(CollectionDraft,draft_id)
    row=db.scalar(select(CardInstallment).where(CardInstallment.id==installment_id
        ).with_for_update().execution_options(populate_existing=True))
    if (row is None or row.state!="planned" or row.version!=expected_version
            or row.consent_id!=initial_consent_id or row.due_on!=initial_due_on
            or row.consent_version!=inspection["consent_version"] or row.due_on!=today
            or row.amount_minor!=draft.amount_minor):
        raise ValueError("Installment unavailable or terms mismatch")
    # The route is resolved from the same scoped application, not the
    # caller's token. Existing local token and consent checks remain required.
    route=resolve_installment_route(db,merchant_id=merchant_id,application_id=application_id)
    try:
        with db.begin_nested():
            row.draft_id=draft_id;row.state="reserved";row.version+=1
            db.flush()
            if route is not None:
                record_installment_route(db,route=route,installment=row,draft=draft)
                db.flush()
    except IntegrityError:
        raise ValueError("Draft already reserved") from None
    return row


def cancel_installment(db, *, merchant_id, application_id, customer_id, installment_id, expected_version):
    _customer(db,merchant_id,application_id,customer_id)
    if type(expected_version) is not int or expected_version<0:
        raise ValueError("Invalid installment version")
    row=db.scalar(select(CardInstallment).join(CardConsent,CardConsent.id==CardInstallment.consent_id)
        .join(PaymentToken,PaymentToken.id==CardConsent.token_id).where(CardInstallment.id==installment_id,
        PaymentToken.application_id==application_id,PaymentToken.customer_id==customer_id
        ).with_for_update(of=CardInstallment).execution_options(populate_existing=True))
    if row is None or row.state not in {"planned","reserved"} or row.version!=expected_version:
        raise ValueError("Installment unavailable or version conflict")
    if db.scalar(select(LoanRepaymentHold.id).where(LoanRepaymentHold.installment_id==row.id)) is not None:
        raise ValueError("Loan-bound installment requires coordinated lifecycle cancellation")
    row.state="cancelled";row.version+=1
    db.flush()
    return row


def installment_payload(row):
    return {"id":row.id,"consent_id":row.consent_id,"draft_id":row.draft_id,"period":row.period,
        "due_on":row.due_on.isoformat(),"amount_minor":row.amount_minor,"currency":"LSL",
        "state":row.state,"version":row.version,"dispatch_enabled":False,"execution_authorized":False}
