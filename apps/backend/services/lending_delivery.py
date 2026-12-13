"""Opt-in test notification delivery. No provider or financial operations."""
from datetime import timedelta
import hmac
import ipaddress
import json
import re
import time

import httpx
from sqlalchemy import select

from core.security import sha256_text, webhook_signature
from database.config.config import settings
from database.models import Application, Event, Merchant, WebhookDelivery, WebhookEndpoint
from services.crypto_service import decrypt_local_secret
from services.lending_company import binding_active, find_binding, get_contract, utc
from services.lending_request_events import TYPES, FIXTURE_SECRET
from services.webhooks import event_payload
from utils.helpers import utcnow

DELAYS = (60, 300, 1800, 7200)
URL = re.compile(r"https://([a-z0-9-]+(?:[.][a-z0-9-]+)+)(/[a-zA-Z0-9_/-]+)")


def approved(db, app_id, merchant_id):
    config = settings.LENDING_TEST_WEBHOOKS.get(app_id)
    if not config or config.get("merchant_id") != merchant_id:
        return None
    endpoint = db.get(WebhookEndpoint, config.get("endpoint_id") or "-")
    if (not endpoint or not endpoint.enabled or endpoint.application_id != app_id
            or endpoint.merchant_id != merchant_id or endpoint.url != config.get("url")
            or endpoint.signing_secret_hash != config.get("secret_sha256")
            or not isinstance(endpoint.event_types, list) or sorted(endpoint.event_types, key=str) != sorted(TYPES)):
        return None
    match = URL.fullmatch(endpoint.url)
    try:
        ip = ipaddress.IPv4Address(config.get("ipv4", ""))
    except ValueError:
        return None
    if not match or not ip.is_global or ip.is_multicast or ip.is_reserved:
        return None
    app = db.get(Application, app_id)
    merchant = db.get(Merchant, merchant_id)
    if (not merchant or merchant.status != "active" or not app or app.merchant_id != merchant_id
            or not binding_active(db, find_binding(db, app_id), app, get_contract(db, merchant_id))):
        return None
    return endpoint, str(ip), match[1], match[2]


def enqueue(db, event):
    target = approved(db, event.application_id, event.merchant_id)
    if target:
        db.add(WebhookDelivery(event_id=event.id, webhook_endpoint_id=target[0].id))
        db.flush()


def _send(ip, host, path, body, headers):
    # Connect to the reviewed address only. Use the original host for TLS
    # certificate verification and HTTP routing, never follow redirects.
    with httpx.Client(timeout=8, follow_redirects=False, trust_env=False) as client:
        with client.stream("POST", "https://" + ip + path, content=body,
                           headers={**headers, "Host": host}, extensions={"sni_hostname": host}) as response:
            return response.status_code


def deliver(db, delivery_id):
    # A duplicate task waits for the current attempt, then sees the committed
    # status/deadline. A process crash may redeliver the same stable event ID.
    row = db.scalar(select(WebhookDelivery).where(WebhookDelivery.id == delivery_id)
                    .execution_options(populate_existing=True).with_for_update())
    if not row or row.status not in ("pending", "retrying") or (
            row.next_attempt_at and utc(row.next_attempt_at) > utc(utcnow())):
        db.commit()
        return row
    event = db.get(Event, row.event_id)
    target = approved(db, event.application_id, event.merchant_id) if event and event.event_type in TYPES else None
    row.next_attempt_at = None
    row.last_error = None
    if not target or target[0].id != row.webhook_endpoint_id:
        row.status = "cancelled"
    elif row.attempt_count >= len(DELAYS) + 1:
        row.status = "failed"
    else:
        endpoint, ip, host, path = target
        try:
            secret = decrypt_local_secret(endpoint.secret_ciphertext)
            if not secret or secret == FIXTURE_SECRET or not hmac.compare_digest(
                    sha256_text(secret), endpoint.signing_secret_hash):
                raise ValueError("Unapproved signing key")
        except Exception:
            row.status = "failed"
            row.last_error = "signing_key_unavailable"
        else:
            body = json.dumps(event_payload(event), separators=(",", ":"), sort_keys=True).encode()
            headers = {"Content-Type": "application/json", "X-IPB-Event-ID": event.public_id,
                       "X-IPB-Event": event.event_type,
                       "X-IPB-Signature": webhook_signature(secret, int(time.time()), body)}
            row.attempt_count += 1
            try:
                code = _send(ip, host, path, body, headers)
            except httpx.HTTPError:
                code = None
            row.last_status_code = code
            if code and 200 <= code < 300:
                row.status = "delivered"
            elif (code in (None, 408, 429) or 500 <= code < 600) and row.attempt_count <= len(DELAYS):
                row.status = "retrying"
                row.next_attempt_at = utcnow() + timedelta(seconds=DELAYS[row.attempt_count - 1])
            else:
                row.status = "failed"
    db.commit()
    return row


def monitor(db, ctx, event):
    row = db.scalar(select(WebhookDelivery).join(WebhookEndpoint,
        WebhookEndpoint.id == WebhookDelivery.webhook_endpoint_id).where(
            WebhookDelivery.event_id == event.id, WebhookEndpoint.application_id == ctx.application.id,
            WebhookEndpoint.merchant_id == ctx.merchant.id).order_by(WebhookDelivery.created_at.desc()).limit(1))
    return {"event_id": event.public_id, "status": row.status if row else "not_queued",
            "attempt_count": row.attempt_count if row else 0,
            "next_attempt_at": utc(row.next_attempt_at) if row else None,
            "last_status_code": row.last_status_code if row else None,
            "financial_evidence": False, "money_moved": False}
