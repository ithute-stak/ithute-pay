"""Explicitly invoked offline worker; no network, timer or accounting side effects."""
from datetime import date
from decimal import Decimal
from sqlalchemy import select
from database.models import Application, CardInstallment, CardConsent, PaymentToken, PaymentCustomer
from database.schemas.collections import CollectionRequest
from .collection_drafts import _scope, create_collection_draft
from .card_installments import reserve_installment
from database.models.iveri_payfac import IVeriPayfacInstallmentRoute
from .payfac_installment_routes import route_payload


def discover_due(db, *, merchant_id, application_id, today, limit=100):
    if type(today) is not date or type(limit) is not int or not 1<=limit<=200:
        raise ValueError("Invalid due discovery bounds")
    if db.scalar(_scope(merchant_id,application_id)) is None:
        raise ValueError("Unavailable test application")
    return db.execute(select(CardInstallment.id,PaymentToken.customer_id,PaymentToken.public_token,
        CardInstallment.amount_minor,CardInstallment.version)
        .join(CardConsent,CardConsent.id==CardInstallment.consent_id)
        .join(PaymentToken,PaymentToken.id==CardConsent.token_id)
        .join(PaymentCustomer,PaymentCustomer.id==PaymentToken.customer_id)
        .where(PaymentToken.application_id==application_id,PaymentCustomer.application_id==application_id,
            PaymentCustomer.state=="active",PaymentToken.state=="fixture",
            CardConsent.state=="fixture",CardInstallment.state=="planned",
            CardInstallment.due_on==today,CardConsent.starts_on<=today,CardConsent.ends_on>=today,
            CardInstallment.consent_version==CardConsent.version,
            CardConsent.token_version==PaymentToken.version,
            CardConsent.credential_revision==PaymentToken.credential_revision,
            CardInstallment.amount_minor<=CardConsent.maximum_minor)
        .order_by(CardInstallment.due_on,CardInstallment.id).limit(limit)).all()


def lock_due_application(db, *, merchant_id, application_id):
    # PostgreSQL NO KEY UPDATE serializes rehearsal workers per application
    # without blocking ordinary foreign-key key-share locks.
    if db.scalar(_scope(merchant_id,application_id).with_for_update(of=Application,key_share=True)) is None:
        raise ValueError("Unavailable test application")


def prepare_due(db, *, merchant_id, application_id, today, limit=100):
    """Caller owns the outer transaction. Each item is independently atomic."""
    scope=dict(merchant_id=merchant_id,application_id=application_id)
    lock_due_application(db,**scope)
    results=[]
    for candidate in discover_due(db,**scope,today=today,limit=limit):
        iid,cid,token,minor,version=candidate
        reference="installment-"+iid
        try:
            with db.begin_nested():
                request=CollectionRequest.model_validate({
                    "amount":format(Decimal(minor)/100,".2f"),"reference":reference,
                    "instrument":{"type":"card","customer_id":cid,"payment_token":token}})
                draft=create_collection_draft(db,**scope,key=reference,request=request)
                row=reserve_installment(db,**scope,installment_id=iid,draft_id=draft.id,
                    today=today,expected_version=version)
                result={"installment_id":iid,"draft_id":row.draft_id,"amount_minor":minor,"state":"reserved"}
                evidence=db.get(IVeriPayfacInstallmentRoute,iid)
                if evidence is not None:
                    result["payfac_route"]=route_payload(evidence)
            results.append(result)
        except ValueError:
            results.append({"installment_id":iid,"amount_minor":minor,"state":"blocked"})
    return {"items":results,"dispatch_enabled":False,"posting_enabled":False,
            "execution_authorized":False}
