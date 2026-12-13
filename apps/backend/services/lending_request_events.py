"""Transactional test notifications. No generic fan-out; dedicated subscriptions only."""
import json
import time

from sqlalchemy import and_, or_, select

from core.security import webhook_signature
from database.models import Event
from services.webhooks import event_payload
from utils.helpers import public_id

PREFIX = "lending.rehearsal.mpesa."
TYPES = (PREFIX + "prepared", PREFIX + "cancelled")
FIXTURE_SECRET = "ipay-lending-offline-fixture-v1"


def record(db, row):
    # Called only on a new transition, in the same transaction as the request.
    if row.environment != "test" or (row.status, row.version) not in {("prepared", 0), ("cancelled", 1)}:
        raise ValueError("Unexpected rehearsal transition")
    event = Event(public_id=public_id("evt"), merchant_id=row.merchant_id,
                 application_id=row.application_id, event_type=PREFIX + row.status,
                 data_json={"schema_version": 1, "environment": "test",
                            "application_id": row.application_id, "merchant_id": row.merchant_id,
                            "request_id": row.id, "kind": row.kind, "version": row.version,
                            "status": row.status, "execution_authorized": False,
                            "financial_evidence": False, "money_moved": False})
    db.add(event)
    db.flush()
    from services.lending_delivery import enqueue
    enqueue(db, event)


def _query(ctx):
    return select(Event).where(Event.merchant_id == ctx.merchant.id,
                               Event.application_id == ctx.application.id,
                               Event.event_type.in_(TYPES))


def find(db, ctx, event_id):
    return db.scalar(_query(ctx).where(Event.public_id == event_id))


def history(db, ctx, limit, before):
    query = _query(ctx)
    if before:
        cursor = find(db, ctx, before)
        if cursor is None:
            return None
        query = query.where(or_(Event.created_at < cursor.created_at,
            and_(Event.created_at == cursor.created_at, Event.id < cursor.id)))
    rows = db.scalars(query.order_by(Event.created_at.desc(), Event.id.desc()).limit(limit + 1)).all()
    from services.lending_delivery import approved
    return {"items": [event_payload(e) for e in rows[:limit]],
            "next_before": rows[limit - 1].public_id if len(rows) > limit else None,
            "webhook_delivery_enabled": bool(approved(db, ctx.application.id, ctx.merchant.id))}


def fixture(event):
    body = json.dumps(event_payload(event), separators=(",", ":"), sort_keys=True)
    signature = webhook_signature(FIXTURE_SECRET, int(time.time()), body.encode())
    return {"mode": "offline_fixture", "webhook_delivery_enabled": False, "body": body,
            "headers": {"Content-Type": "application/json", "X-IPB-Signature": signature,
                        "X-IPB-Event": event.event_type, "X-IPB-Event-ID": event.public_id}}
