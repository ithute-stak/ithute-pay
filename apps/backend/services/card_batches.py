"""Persistent offline batch runs. Results are historical reservations, not payments."""
from datetime import date
import re
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from database.models import CardBatch, CardBatchItem
from .collection_drafts import _scope
from .card_due_worker import prepare_due


def batch_payload(db, row):
    items=db.scalars(select(CardBatchItem).where(CardBatchItem.batch_id==row.id)
        .order_by(CardBatchItem.installment_id)).all()
    return {"id":row.id,"due_on":row.due_on.isoformat(),"item_limit":row.item_limit,
        "reserved_count":sum(x.outcome=="reserved" for x in items),
        "blocked_count":sum(x.outcome=="blocked" for x in items),
        "reserved_minor":sum(x.amount_minor for x in items if x.outcome=="reserved"),
        "currency":"LSL","items":[{"installment_id":x.installment_id,"draft_id":x.draft_id,
            "amount_minor":x.amount_minor,"outcome":x.outcome} for x in items],
        "historical_snapshot":True,"dispatch_enabled":False,"posting_enabled":False,
        "execution_authorized":False}


def get_batch(db, *, merchant_id, application_id, batch_id):
    row=db.scalar(select(CardBatch).where(CardBatch.id==batch_id,
        CardBatch.application_id==application_id,CardBatch.application_id.in_(_scope(merchant_id,application_id))))
    if row is None:
        raise ValueError("Unavailable batch")
    return batch_payload(db,row)


def prepare_batch_run(db, *, merchant_id, application_id, key, today, limit=100):
    if (not isinstance(key,str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}",key)
            or type(today) is not date or type(limit) is not int or not 1<=limit<=200):
        raise ValueError("Invalid batch identity or bounds")
    if db.scalar(_scope(merchant_id,application_id)) is None:
        raise ValueError("Unavailable test application")
    lookup=select(CardBatch).where(CardBatch.application_id==application_id,CardBatch.idempotency_key==key)
    row=db.scalar(lookup)
    if row is None:
        try:
            with db.begin_nested():
                row=CardBatch(application_id=application_id,idempotency_key=key,due_on=today,item_limit=limit)
                db.add(row);db.flush()
                result=prepare_due(db,merchant_id=merchant_id,application_id=application_id,today=today,limit=limit)
                for item in result["items"]:
                    db.add(CardBatchItem(batch_id=row.id,installment_id=item["installment_id"],
                        draft_id=item.get("draft_id"),amount_minor=item["amount_minor"],outcome=item["state"]))
                db.flush()
        except IntegrityError:
            row=db.scalar(lookup)
            if row is None:
                raise ValueError("Conflicting batch reservation") from None
    if row.due_on!=today or row.item_limit!=limit:
        raise ValueError("Batch key reused with different terms")
    return batch_payload(db,row)
