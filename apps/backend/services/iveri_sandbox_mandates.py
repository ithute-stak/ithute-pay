"""Local sandbox mandate drafts bound to retained test tokens.

A mandate draft is not cardholder authorization, provider enrollment or a payment.
No network, token-chain advancement, automatic retry, schedule dispatch or ledger
posting is performed by this service. All callers own their transactions.
"""
from datetime import date,timedelta
import re
from sqlalchemy import select
from database.models import CardConsent,PaymentToken
from providers.iveri import environment_profiles as profiles
from providers.iveri.credential_binding import credential_revision
from . import iveri_sandbox_tokens as vault

STATE="sandbox_test"


def _current_token(db, *, merchant_id,application_id,token_id,expected_profile_version,today):
    if type(today) is not date or type(expected_profile_version) is not int:
        raise ValueError("Invalid test date or profile revision")
    profile=profiles.scope(db,merchant_id,application_id,"sandbox")
    if profile is None or profile.state!="staged" or profile.version!=expected_profile_version:
        raise ValueError("Current sandbox profile required")
    revision=credential_revision(profile.ciphertext)
    cfg=vault._profile(db,merchant_id,application_id,expected_profile_version,revision)
    # Customer before token lock, consistent with token revocation.
    candidate=db.scalar(select(PaymentToken).where(PaymentToken.id==token_id,
        PaymentToken.application_id==application_id))
    if candidate is None:
        raise ValueError("Unavailable test token")
    customer_id=candidate.customer_id
    vault._fixture_customer(db,merchant_id,application_id,customer_id)
    token=db.scalar(select(PaymentToken).where(PaymentToken.id==token_id,
        PaymentToken.application_id==application_id,PaymentToken.customer_id==customer_id
        ).with_for_update().execution_options(populate_existing=True))
    if (token is None or token.state!=vault.STATE or token.credential_revision!=revision
            or not token.ciphertext):
        raise ValueError("Unavailable current test token")
    secret,_=vault._decode(token,cfg,dict(merchant_id=merchant_id,application_id=application_id,
        customer_id=customer_id),today)
    return token,secret,profiles._decode(profile,merchant_id)


def payload(row):
    return {"id":row.id,"token_id":row.token_id,"reference":row.reference,
        "maximum_minor":row.maximum_minor,"currency":row.currency,"frequency":row.frequency,
        "starts_on":row.starts_on.isoformat(),"ends_on":row.ends_on.isoformat(),
        "state":row.state,"version":row.version,"consent_verified":False,
        "provider_certified":False,"payment_enabled":False,"dispatch_enabled":False,
        "posting_enabled":False}


def stage_mandate(db, *, merchant_id,application_id,token_id,expected_profile_version,
                  expected_token_version,reference,evidence_sha256,maximum_minor,
                  starts_on,ends_on,frequency,today,confirm_synthetic_only):
    if (confirm_synthetic_only is not True or type(expected_token_version) is not int
            or not isinstance(reference,str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}",reference)
            or not isinstance(evidence_sha256,str) or not re.fullmatch(r"[0-9a-f]{64}",evidence_sha256)
            or evidence_sha256=="0"*64 or type(maximum_minor) is not int or not 1<=maximum_minor<=100000
            or type(today) is not date or type(starts_on) is not date or type(ends_on) is not date
            or not today<=starts_on<=ends_on<=today+timedelta(days=366)
            or frequency not in ("once","monthly") or (frequency=="once" and starts_on!=ends_on)):
        raise ValueError("Invalid bounded synthetic mandate terms")
    token,secret,profile=_current_token(db,merchant_id=merchant_id,application_id=application_id,
        token_id=token_id,expected_profile_version=expected_profile_version,today=today)
    if (token.version!=expected_token_version or profile.currency!="LSL"
            or "recurring" not in profile.products or profile.max_amount_minor is None
            or maximum_minor>profile.max_amount_minor):
        raise ValueError("Current token and configured recurring limit required")
    vault._validate_token(secret,ends_on)
    terms=dict(evidence_sha256=evidence_sha256,maximum_minor=maximum_minor,starts_on=starts_on,
        ends_on=ends_on,frequency=frequency,currency="LSL",credential_revision=token.credential_revision,
        token_version=token.version)
    existing=db.scalar(select(CardConsent).where(CardConsent.token_id==token.id,
        CardConsent.reference==reference).with_for_update().execution_options(populate_existing=True))
    if existing is not None:
        if existing.state!=STATE or any(getattr(existing,k)!=v for k,v in terms.items()):
            raise ValueError("Conflicting or revoked mandate draft")
        return payload(existing)
    row=CardConsent(token_id=token.id,reference=reference,state=STATE,**terms)
    db.add(row);db.flush()
    return payload(row)


def inspect_mandate(db, *, merchant_id,application_id,mandate_id,expected_profile_version,
                    expected_mandate_version,amount_minor,due_on,today):
    if (type(today) is not date or type(due_on) is not date or due_on!=today
            or type(amount_minor) is not int or amount_minor<=0 or type(expected_mandate_version) is not int):
        raise ValueError("Exact due-date test and positive amount required")
    candidate=db.scalar(select(CardConsent).join(PaymentToken,PaymentToken.id==CardConsent.token_id)
        .where(CardConsent.id==mandate_id,PaymentToken.application_id==application_id))
    if candidate is None:
        raise ValueError("Unavailable sandbox mandate")
    token,_,profile=_current_token(db,merchant_id=merchant_id,application_id=application_id,
        token_id=candidate.token_id,expected_profile_version=expected_profile_version,today=today)
    row=db.scalar(select(CardConsent).where(CardConsent.id==mandate_id,CardConsent.token_id==token.id
        ).with_for_update().execution_options(populate_existing=True))
    if (row is None or row.state!=STATE or row.version!=expected_mandate_version
            or row.token_version!=token.version or row.credential_revision!=token.credential_revision
            or row.currency!="LSL" or profile.currency!="LSL" or "recurring" not in profile.products
            or profile.max_amount_minor is None or not 1<=amount_minor<=min(row.maximum_minor,profile.max_amount_minor)
            or not row.starts_on<=today<=row.ends_on
            or (row.frequency=="once" and today!=row.starts_on)
            or (row.frequency=="monthly" and today.day!=row.starts_on.day)):
        raise ValueError("Test collection outside mandate draft")
    # Monthly dates are exact day-of-month only, without implicit rollover.
    # This is a read-only terms assessment, not an installment reservation.
    return {**payload(row),"amount_minor":amount_minor,"due_on":due_on.isoformat(),
        "local_terms_match":True,"schedule_verified":False,"execution_authorized":False,
        "retry_authorized":False,"balance_verified":False}


def revoke_mandate(db, *, merchant_id,application_id,mandate_id,expected_version):
    if type(expected_version) is not int or expected_version<0:
        raise ValueError("Invalid mandate version")
    candidate=db.scalar(select(CardConsent).join(PaymentToken,PaymentToken.id==CardConsent.token_id)
        .where(CardConsent.id==mandate_id,PaymentToken.application_id==application_id))
    if candidate is None:
        raise ValueError("Unavailable sandbox mandate")
    token=db.get(PaymentToken,candidate.token_id)
    vault._fixture_customer(db,merchant_id,application_id,token.customer_id,active=False)
    row=db.scalar(select(CardConsent).where(CardConsent.id==mandate_id,CardConsent.token_id==token.id
        ).with_for_update().execution_options(populate_existing=True))
    if row is None or row.state!=STATE or row.version!=expected_version:
        raise ValueError("Unavailable mandate or version conflict")
    # All local planned/held periods are cancelled atomically with the draft.
    # There are no external payments or financial reservations to release.
    from database.models import CardInstallment
    from .iveri_sandbox_installments import PLANNED,HELD,CANCELLED
    items=db.scalars(select(CardInstallment).where(CardInstallment.consent_id==row.id,
        CardInstallment.state.in_((PLANNED,HELD))).with_for_update().execution_options(populate_existing=True)).all()
    for item in items:
        if item.draft_id is not None:
            raise ValueError("Unexpected financial draft association")
    for item in items:
        item.state=CANCELLED;item.version+=1
    row.state="revoked";row.version+=1
    db.flush()
    return payload(row)
