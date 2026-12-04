"""Internal unified collection draft store. Caller owns transaction and authorization."""
from decimal import Decimal
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from database.models import CollectionDraft, Application, Merchant, PaymentToken
from database.models.collection import CollectionTokenBinding, LoanRepaymentHold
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
        token_row=None
        if plan['provider']=='iveri':
            from .payment_tokens import resolve_fixture
            from database.schemas.collections import CollectionRequest
            instrument=CollectionRequest.model_validate(request.model_dump()).instrument
            resolve_fixture(db,merchant_id=merchant_id,application_id=application_id,
                            customer_id=str(instrument.customer_id),public_token=instrument.payment_token)
            token_row=db.scalar(select(PaymentToken).where(PaymentToken.application_id==application_id,
                PaymentToken.customer_id==str(instrument.customer_id),PaymentToken.public_token==instrument.payment_token))
            if token_row is None:
                raise ValueError('Token unavailable')
        try:
            with db.begin_nested():
                row=model(application_id=application_id,idempotency_key=key,**terms)
                db.add(row)
                db.flush()
                if token_row is not None:
                    db.add(CollectionTokenBinding(draft_id=row.id,token_id=token_row.id,
                        credential_revision=token_row.credential_revision,token_version=token_row.version,
                        request_fingerprint=row.fingerprint))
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
    # Serialize with card binding/reservation, then check holds in a fresh query.
    locked=db.scalar(select(model.id).where(model.id==draft_id,model.application_id==application_id,
        model.application_id.in_(_scope(merchant_id,application_id))).with_for_update(of=model))
    if locked is None:
        return False
    result=db.execute(update(model).where(model.id==draft_id,
        model.application_id==application_id,model.application_id.in_(_scope(merchant_id,application_id)),
        model.state=="draft",model.version==expected_version,
        ~select(LoanRepaymentHold.id).where(LoanRepaymentHold.draft_id==model.id).exists()
    ).values(state="cancelled",version=model.version+1))
    return result.rowcount==1


def collection_payload(row):
    return {"id":row.id,"reference":row.reference,"provider":row.provider,
        "payment_method":row.payment_method,"amount":format(Decimal(row.amount_minor)/100,".2f"),
        "currency":row.currency,"state":row.state,"version":row.version,
        "dispatch_enabled":False,"posting_enabled":False}
