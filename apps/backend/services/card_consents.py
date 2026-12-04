"""Synthetic consent lifecycle. A hash is not proof of cardholder authorization."""
from datetime import date
import re
from sqlalchemy import select
from database.models import CardConsent, PaymentToken
from .payment_tokens import _customer, resolve_fixture
from .collection_binding import inspect_bound_collection
from database.models.collection import CollectionDraft, CollectionTokenBinding


def register_consent_fixture(db, *, merchant_id, application_id, customer_id, public_token,
                             reference, evidence_sha256, maximum_minor, starts_on, ends_on, frequency):
    if (not isinstance(reference,str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}",reference)
            or not isinstance(evidence_sha256,str) or not re.fullmatch(r"[0-9a-f]{64}",evidence_sha256)
            or evidence_sha256=="0"*64 or type(maximum_minor) is not int
            or not 1<=maximum_minor<=9999999999 or type(starts_on) is not date
            or type(ends_on) is not date or starts_on>ends_on or frequency not in {"once","monthly"}):
        raise ValueError("Invalid consent fixture terms")
    resolve_fixture(db,merchant_id=merchant_id,application_id=application_id,
                    customer_id=customer_id,public_token=public_token)
    token=db.scalar(select(PaymentToken).where(PaymentToken.application_id==application_id,
        PaymentToken.customer_id==customer_id,PaymentToken.public_token==public_token
    ).with_for_update().execution_options(populate_existing=True))
    if token is None:
        raise ValueError("Unavailable token")
    terms=dict(evidence_sha256=evidence_sha256,maximum_minor=maximum_minor,
        starts_on=starts_on,ends_on=ends_on,frequency=frequency,currency="LSL",
        credential_revision=token.credential_revision,token_version=token.version)
    row=db.scalar(select(CardConsent).where(CardConsent.token_id==token.id,
        CardConsent.reference==reference).execution_options(populate_existing=True))
    if row is not None:
        if any(getattr(row,k)!=v for k,v in terms.items()):
            raise ValueError("Conflicting consent terms")
        return row
    row=CardConsent(token_id=token.id,reference=reference,**terms)
    db.add(row);db.flush()
    return row


def revoke_consent_fixture(db, *, merchant_id, application_id, customer_id, consent_id, expected_version):
    _customer(db,merchant_id,application_id,customer_id)
    if type(expected_version) is not int or expected_version<0:
        raise ValueError("Invalid consent version")
    row=db.scalar(select(CardConsent).join(PaymentToken,PaymentToken.id==CardConsent.token_id).where(
        CardConsent.id==consent_id,PaymentToken.application_id==application_id,
        PaymentToken.customer_id==customer_id
    ).with_for_update(of=CardConsent).execution_options(populate_existing=True))
    if row is None or row.state!="fixture" or row.version!=expected_version:
        raise ValueError("Unavailable consent or version conflict")
    row.state="revoked";row.version+=1
    db.flush()
    return row


def inspect_consent_fixture(db, *, merchant_id, application_id, draft_id, consent_id, due_on):
    if type(due_on) is not date:
        raise ValueError("Invalid rehearsal date")
    inspect_bound_collection(db,merchant_id=merchant_id,application_id=application_id,draft_id=draft_id)
    draft=db.get(CollectionDraft,draft_id)
    binding=db.get(CollectionTokenBinding,draft_id)
    row=db.scalar(select(CardConsent).where(CardConsent.id==consent_id,
        CardConsent.token_id==binding.token_id).with_for_update().execution_options(populate_existing=True))
    if (row is None or row.state!="fixture" or row.credential_revision!=binding.credential_revision
            or row.token_version!=binding.token_version or row.currency!=draft.currency
            or draft.amount_minor>row.maximum_minor or not row.starts_on<=due_on<=row.ends_on):
        raise ValueError("Consent fixture not applicable")
    return {"draft_id":draft_id,"consent_id":row.id,"consent_version":row.version,
            "local_terms_match":True,"schedule_verified":False,"consent_verified":False,
            "dispatch_enabled":False,"posting_enabled":False,"execution_authorized":False}
