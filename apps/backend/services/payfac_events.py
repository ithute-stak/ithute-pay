"""Durable, redacted PayFac rehearsal events, with no external delivery.

The caller owns the transaction. Do not call publish_event: its normal
webhook and realtime fan-out would deliver rehearsal data to existing
subscribers. The normal payment event engine is otherwise unchanged.
"""
import json
import time

from sqlalchemy import and_, or_, select

from core.security import webhook_signature
from database.models import Event
from services.webhooks import event_payload
from utils.helpers import public_id

PREFIX = "payfac.rehearsal."
EVENT_TYPES = {
    ("disbursement", "pending"): PREFIX + "disbursement.proposed",
    ("disbursement", "reviewed"): PREFIX + "disbursement.reviewed",
    ("beneficiary", "pending"): PREFIX + "beneficiary.proposed",
    ("beneficiary", "reviewed"): PREFIX + "beneficiary.reviewed",
    ("beneficiary", "suspended"): PREFIX + "beneficiary.suspended",
}
# Public conformance fixture only. Never use as a real webhook secret.
FIXTURE_SECRET = "payfac-offline-rehearsal-v1"


RENEWAL_EVENT = PREFIX + "beneficiary.renewed"


def record(db, *, merchant_id, application_id, kind, row, renewal=False):
    if renewal and (kind != "beneficiary" or row.state != "pending"):
        raise ValueError("Renewal event requires a pending beneficiary")
    event_type = RENEWAL_EVENT if renewal else EVENT_TYPES[(kind, row.state)]
    data = {
        "schema_version": 1, "source": "sandbox_rehearsal",
        "application_id": application_id, "state": row.state,
        "borrower_reference": row.borrower_reference,
        "execution_authorized": False, "live_enabled": False,
        "dispatch_enabled": False, "posting_enabled": False,
        "provider_certified": False, "bank_accounts_verified": False,
    }
    if renewal:
        data["master_profile_version"] = row.master_profile_version
    if kind == "disbursement":
        data["loan_reference"] = row.loan_reference
    event = Event(public_id=public_id("evt"), merchant_id=merchant_id,
                  application_id=application_id, event_type=event_type,
                  data_json=data)
    db.add(event)
    db.flush()
    return event


def _scoped(merchant_id, application_id):
    return select(Event).where(
        Event.merchant_id == merchant_id, Event.application_id == application_id,
        Event.event_type.in_([*EVENT_TYPES.values(), RENEWAL_EVENT]),
    )


def find(db, *, merchant_id, application_id, event_id):
    return db.scalar(_scoped(merchant_id, application_id).where(Event.public_id == event_id))


def history(db, *, merchant_id, application_id, limit, before=None):
    query = _scoped(merchant_id, application_id)
    if before is not None:
        cursor = find(db, merchant_id=merchant_id, application_id=application_id, event_id=before)
        if cursor is None:
            return None
        query = query.where(or_(Event.created_at < cursor.created_at,
            and_(Event.created_at == cursor.created_at, Event.id < cursor.id)))
    rows = list(db.scalars(query.order_by(Event.created_at.desc(), Event.id.desc())
                          .limit(limit + 1)).all())
    return {
        "items": [event_payload(row) for row in rows[:limit]],
        "next_before": rows[limit - 1].public_id if len(rows) > limit else None,
        "webhook_delivery_enabled": False,
    }


def webhook_preview(event):
    # Exact existing webhook serialization and signature format.
    body = json.dumps(event_payload(event), separators=(",", ":"), sort_keys=True)
    signature = webhook_signature(FIXTURE_SECRET, int(time.time()), body.encode("utf-8"))
    return {
        "mode": "offline_fixture", "webhook_delivery_enabled": False,
        "body": body,
        "headers": {
            "Content-Type": "application/json",
            "User-Agent": "Ithute Pay Bridge-Webhooks/1.0",
            "X-IPB-Signature": signature,
            "X-IPB-Event": event.event_type,
            "X-IPB-Event-ID": event.public_id,
        },
    }
