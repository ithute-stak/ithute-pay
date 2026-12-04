"""Local fixture eligibility check, never an execution authorization."""
from sqlalchemy import select
from database.models import CollectionDraft, PaymentToken
from database.models.collection import CollectionTokenBinding
from .collection_drafts import _scope
from .payment_tokens import resolve_fixture


def inspect_bound_collection(db, *, merchant_id, application_id, draft_id):
    draft=db.scalar(select(CollectionDraft).where(CollectionDraft.id==draft_id,
        CollectionDraft.application_id==application_id,
        CollectionDraft.application_id.in_(_scope(merchant_id,application_id))
    ).with_for_update().execution_options(populate_existing=True))
    if draft is None or draft.state!="draft" or draft.provider!="iveri" or draft.payment_method!="card":
        raise ValueError("Unavailable card draft")
    binding=db.get(CollectionTokenBinding,draft.id)
    if binding is None or binding.request_fingerprint!=draft.fingerprint:
        raise ValueError("Missing or inconsistent token binding")
    token=db.scalar(select(PaymentToken).where(PaymentToken.id==binding.token_id,
        PaymentToken.application_id==application_id).execution_options(populate_existing=True))
    if token is None:
        raise ValueError("Unavailable scoped token")
    resolve_fixture(db,merchant_id=merchant_id,application_id=application_id,
                    customer_id=token.customer_id,public_token=token.public_token)
    if token.version!=binding.token_version or token.credential_revision!=binding.credential_revision:
        raise ValueError("Token binding no longer current")
    return {"draft_id":draft.id,"local_binding_valid":True,"dispatch_enabled":False,
            "posting_enabled":False,"execution_authorized":False}
