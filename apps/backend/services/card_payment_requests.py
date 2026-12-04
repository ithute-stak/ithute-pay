"""Offline payment requests: no public URL, provider calls or payment authority."""
from datetime import date, timedelta
import re
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from database.models import CardPaymentRequest
from .collection_drafts import _scope
from .payment_tokens import _customer, _revision


def create_request(db, *, merchant_id, application_id, customer_id, key, reference,
                   amount_minor, today, expires_on):
    if (any(not isinstance(v,str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}",v) for v in (key,reference))
            or type(amount_minor) is not int or not 1<=amount_minor<=9999999999
            or type(today) is not date or type(expires_on) is not date):
        raise ValueError("Invalid payment request terms")
    if db.scalar(_scope(merchant_id,application_id)) is None:
        raise ValueError("Unavailable test application")
    lookup=select(CardPaymentRequest).where(CardPaymentRequest.application_id==application_id,
        CardPaymentRequest.idempotency_key==key)
    row=db.scalar(lookup)
    terms=dict(customer_id=customer_id,reference=reference,amount_minor=amount_minor,expires_on=expires_on)
    if row is None:
        if not 1<=(expires_on-today).days<=30:
            raise ValueError("Expiry must be within 30 days")
        customer=_customer(db,merchant_id,application_id,customer_id)
        if customer.state!="active":
            raise ValueError("Customer disabled")
        revision,_=_revision(db,merchant_id,application_id)
        try:
            with db.begin_nested():
                row=CardPaymentRequest(application_id=application_id,idempotency_key=key,
                    credential_revision=revision,**terms)
                db.add(row);db.flush()
        except IntegrityError:
            row=db.scalar(lookup)
            if row is None:
                raise ValueError("Conflicting payment reference") from None
    if any(getattr(row,k)!=v for k,v in terms.items()):
        raise ValueError("Conflicting payment request terms")
    return row


def _owned(db,merchant_id,application_id,request_id):
    row=db.scalar(select(CardPaymentRequest).where(CardPaymentRequest.id==request_id,
        CardPaymentRequest.application_id==application_id,
        CardPaymentRequest.application_id.in_(_scope(merchant_id,application_id))
    ).with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise ValueError("Unavailable payment request")
    return row


def inspect_request(db, *, merchant_id, application_id, request_id, today):
    if type(today) is not date:
        raise ValueError("Invalid inspection date")
    row=_owned(db,merchant_id,application_id,request_id)
    if row.state!="draft" or today>=row.expires_on:
        raise ValueError("Payment request cancelled or expired")
    customer=_customer(db,merchant_id,application_id,row.customer_id)
    revision,_=_revision(db,merchant_id,application_id)
    if customer.state!="active" or revision!=row.credential_revision:
        raise ValueError("Payment request binding unavailable")
    return {"id":row.id,"local_terms_valid":True,"checkout_url":None,
            "dispatch_enabled":False,"execution_authorized":False,"posting_enabled":False}


def cancel_request(db, *, merchant_id, application_id, request_id, expected_version):
    if type(expected_version) is not int or expected_version<0:
        raise ValueError("Invalid payment request version")
    row=_owned(db,merchant_id,application_id,request_id)
    if row.state!="draft" or row.version!=expected_version:
        raise ValueError("Payment request state or version conflict")
    row.state="cancelled";row.version+=1
    db.flush()
    return row


def request_payload(row,today):
    if type(today) is not date:
        raise ValueError("Invalid inspection date")
    return {"id":row.id,"customer_id":row.customer_id,"reference":row.reference,
            "amount_minor":row.amount_minor,"currency":"LSL","expires_on":row.expires_on.isoformat(),
            "state":"expired" if row.state=="draft" and today>=row.expires_on else row.state,
            "version":row.version,"checkout_url":None,"dispatch_enabled":False,
            "posting_enabled":False,"execution_authorized":False}
