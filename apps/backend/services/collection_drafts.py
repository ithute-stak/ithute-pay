"""Internal unified collection draft store. Caller owns transaction and authorization."""
from decimal import Decimal
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from database.models import CollectionDraft, Application, Merchant
from .collection_contract import prepare_collection_contract


def _scope(merchant_id, application_id):
    return select(Application.id).join(Merchant,Merchant.id==Application.merchant_id).where(
        Application.id==application_id,Application.merchant_id==merchant_id,
        Application.environment=="test",Application.status=="active",Merchant.status=="active")


def create_collection_draft(db, *, merchant_id, application_id, key, request):
    if db.scalar(_scope(merchant_id,application_id)) is None:
        raise ValueError("Unavailable test application")
    plan=prepare_collection_contract(request,merchant_id=merchant_id,application_id=application_id,key=key)
    model=CollectionDraft
    lookup=select(model).where(model.application_id==application_id,model.idempotency_key==key)
    row=db.scalar(lookup)
    terms=dict(reference=plan["reference"],fingerprint=plan["fingerprint"],provider=plan["provider"],
        payment_method=plan["payment_method"],amount_minor=int(Decimal(plan["amount"])*100),currency=plan["currency"])
    if row is None:
        if plan['provider']=='iveri':
            from .payment_tokens import resolve_fixture
            from database.schemas.collections import CollectionRequest
            instrument=CollectionRequest.model_validate(request.model_dump()).instrument
            resolve_fixture(db,merchant_id=merchant_id,application_id=application_id,
                            customer_id=str(instrument.customer_id),public_token=instrument.payment_token)
        try:
            with db.begin_nested():
                row=model(application_id=application_id,idempotency_key=key,**terms)
                db.add(row)
                db.flush()
        except IntegrityError:
            row=db.scalar(lookup)
            if row is None:
                raise ValueError("Conflicting collection reference") from None
    if any(getattr(row,k)!=v for k,v in terms.items()):
        raise ValueError("Idempotency key reused with different collection terms")
    return row


def cancel_collection_draft(db, *, merchant_id, application_id, draft_id, expected_version):
    if type(expected_version) is not int or expected_version<0:
        raise ValueError("Invalid draft version")
    model=CollectionDraft
    result=db.execute(update(model).where(model.id==draft_id,
        model.application_id==application_id,model.application_id.in_(_scope(merchant_id,application_id)),
        model.state=="draft",model.version==expected_version
    ).values(state="cancelled",version=model.version+1))
    return result.rowcount==1


def collection_payload(row):
    return {"id":row.id,"reference":row.reference,"provider":row.provider,
        "payment_method":row.payment_method,"amount":format(Decimal(row.amount_minor)/100,".2f"),
        "currency":row.currency,"state":row.state,"version":row.version,
        "dispatch_enabled":False,"posting_enabled":False}
