"""Internal customer registry. External references must be opaque identifiers."""
import re
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from database.models import PaymentCustomer
from .collection_drafts import _scope


def register_customer(db, *, merchant_id, application_id, key, external_reference):
    if db.scalar(_scope(merchant_id,application_id)) is None:
        raise ValueError("Unavailable test application")
    if any(not isinstance(v,str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}",v)
           for v in (key,external_reference)):
        raise ValueError("Invalid opaque customer identity")
    model=PaymentCustomer
    lookup=select(model).where(model.application_id==application_id,model.idempotency_key==key)
    row=db.scalar(lookup)
    if row is None:
        try:
            with db.begin_nested():
                row=model(application_id=application_id,idempotency_key=key,external_reference=external_reference)
                db.add(row);db.flush()
        except IntegrityError:
            row=db.scalar(lookup)
            if row is None:
                raise ValueError("Conflicting customer reference") from None
    if row.external_reference!=external_reference:
        raise ValueError("Customer key reused with different identity")
    return row


def get_customer(db, *, merchant_id, application_id, customer_id):
    return db.scalar(select(PaymentCustomer).where(
        PaymentCustomer.id==customer_id,PaymentCustomer.application_id==application_id,
        PaymentCustomer.application_id.in_(_scope(merchant_id,application_id))))


def disable_customer(db, *, merchant_id, application_id, customer_id, expected_version):
    if type(expected_version) is not int or expected_version<0:
        raise ValueError("Invalid customer version")
    model=PaymentCustomer
    result=db.execute(update(model).where(model.id==customer_id,
        model.application_id==application_id,model.application_id.in_(_scope(merchant_id,application_id)),
        model.state=="active",model.version==expected_version
    ).values(state="disabled",version=model.version+1))
    return result.rowcount==1


def customer_payload(row):
    return {"id":row.id,"external_reference":row.external_reference,
            "state":row.state,"version":row.version,"payment_enabled":False}
