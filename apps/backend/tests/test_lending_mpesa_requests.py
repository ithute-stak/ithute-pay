"""Durable requests are isolated, idempotent local evidence, not payments."""
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from database.models import (
    Application, CheckoutSession, CollectionDraft, JournalEntry, LendingMpesaRequest,
    MpesaDirectDisbursementPlan, PaymentIntent, PaymentLink, Payout, ProviderConfiguration, ProviderTransaction,
)
from database.session import SessionLocal
from services.mpesa_direct_disbursement import create as create_admin_plan
from services.mpesa_pass_through_lifecycle import TransactionError
from test_lending_mpesa_preflight import ROOT as PREFLIGHT, setup, _snapshot, terms

ROOT = PREFLIGHT + "/requests"


def headers(company, key="request-key-001"):
    return {**company["requests"], "Idempotency-Key": key}


def post(client, company, kind, body, key="request-key-001"):
    return client.post(ROOT + "/" + kind, headers=headers(company, key), json=body)


def test_request_lifecycle_and_scope(client):
    a, b = setup()
    snap = _snapshot(client, a)
    disbursement = terms(a, purpose="new_loan")
    checkout = terms(a, purpose="installment", expected_snapshot_version=1,
                     expected_snapshot_fingerprint=snap["fingerprint"])
    assert client.post(ROOT+"/disbursement", json=disbursement).status_code == 401
    for key in (a["headers"], a["collection"], a["unbound_requests"], a["live_requests"]):
        assert client.post(ROOT+"/disbursement",headers={**key,"Idempotency-Key":"request-key-001"},json=disbursement).status_code == 403
    assert client.post(ROOT+"/disbursement",headers=a["requests"],json=disbursement).status_code == 400
    assert post(client,a,"disbursement",disbursement,"short").status_code == 409
    assert post(client,b,"disbursement",disbursement).status_code == 409
    assert post(client,a,"disbursement",{**disbursement,"merchant_id":b["merchant"]}).status_code == 422
    response = post(client,a,"disbursement",disbursement)
    assert response.status_code == 201,response.text
    assert response.headers["Cache-Control"] == "no-store"
    first = response.json()
    rid = first["id"]
    assert first["status"] == "prepared" and first["request_identity_reserved"] is True
    assert first["external_company_id"] == a["external"] and first["amount_minor"] == 50000
    for flag in ("dispatch_enabled","posting_enabled","execution_authorized","live_enabled","money_moved",
                 "payout_created","checkout_issued","funds_reserved","financial_evidence","retry_authorized"):
        assert first[flag] is False
    assert post(client,a,"disbursement",{**disbursement,"reference":"LOAN-OPERATION-001"}).json()["id"] == rid
    assert post(client,a,"disbursement",{**disbursement,"amount_minor":50001}).status_code == 409
    assert post(client,a,"disbursement",disbursement,"request-key-002").status_code == 409
    # One unresolved request across kinds for the same company's loan.
    assert post(client,a,"checkout",{**checkout,"reference":"borrower-new-reference"},"request-key-003").status_code == 409
    assert post(client,b,"disbursement",terms(b,purpose="new_loan")).status_code == 201
    assert client.get(ROOT+"/"+rid,headers=b["requests"]).status_code == 404
    assert client.get(ROOT+"/"+rid+"/reconciliation",headers=b["requests"]).status_code == 404
    assert client.post(ROOT+"/"+rid+"/cancel",headers=b["requests"],json={"expected_version":0}).status_code == 404
    assert client.get(ROOT+"/recover",params={"reference":"loan-operation-001"},headers=a["requests"]).json()["id"] == rid
    assert client.get(ROOT,headers=a["requests"]).json()["items"] == [first]
    assert client.post(PREFLIGHT+"/disbursement-preview",headers=a["headers"],json=disbursement).json()["planned_borrower_minor"] == 0
    assert client.post(PREFLIGHT+"/disbursement-preview",headers=a["requests"],json=disbursement).status_code == 403
    assert client.post("/api/v1/payouts",headers=a["requests"],json={}).status_code == 403
    assert client.post("/api/v1/checkout-sessions",headers=a["requests"],json={}).status_code == 403

    reconciliation = client.get(ROOT+"/"+rid+"/reconciliation",headers=a["requests"])
    assert reconciliation.status_code == 200,reconciliation.text
    assert reconciliation.json()["assessment"] == "local_preflight_current",reconciliation.text
    assert reconciliation.json()["reconciliation_complete"] is False
    # The existing sandbox administrator workflow also refuses overlapping
    # references: creating a second local plan is not a review of this request.
    with SessionLocal() as db:
        import pytest
        with pytest.raises(TransactionError):
            create_admin_plan(db,company_id=a["merchant"],application_id=a["app"],actor_id=a["admin"],
                amount_minor=50000,source_reference="loan-operation-001",beneficiary_reference=a["customer"],
                idempotency_key="admin-plan-001")
    with SessionLocal() as db:
        profile = db.get(ProviderConfiguration,a["profile"])
        profile.public_key = "changed-synthetic-public"
        db.commit()
    result = client.get(ROOT+"/"+rid+"/reconciliation",headers=a["requests"]).json()
    assert result["assessment"] == "review_required"
    assert "routing_or_commercial_terms_changed" in result["blockers"]
    # Replay returns the original even when terms drift; it never re-prepares.
    assert post(client,a,"disbursement",disbursement).json()["id"] == rid
    assert client.post(ROOT+"/"+rid+"/cancel",headers=a["requests"],json={"expected_version":1}).status_code == 409
    cancelled = client.post(ROOT+"/"+rid+"/cancel",headers=a["requests"],json={"expected_version":0})
    assert cancelled.status_code == 200,cancelled.text
    assert cancelled.json()["status"] == "cancelled" and cancelled.json()["version"] == 1
    assert client.post(ROOT+"/"+rid+"/cancel",headers=a["requests"],json={"expected_version":0}).json()["id"] == rid
    assert post(client,a,"disbursement",disbursement).json()["status"] == "cancelled"
    assert post(client,a,"disbursement",disbursement,"request-key-004").status_code == 409
    assert client.get(ROOT+"/"+rid+"/reconciliation",headers=a["requests"]).json()["assessment"] == "cancelled_locally"
    # Cancellation releases only the local open-loan guard; a new reference
    # and key can rehearse a different operation.
    second = post(client,a,"checkout",{**checkout,"reference":"borrower-new-reference"},"request-key-003")
    assert second.status_code == 201,second.text
    assert second.json()["kind"] == "checkout"
    assert second.json()["checkout_issued"] is False
    assert second.json()["estimated_commission_minor"] == 500
    second_id = second.json()["id"]
    assert client.get(ROOT+"/"+second_id+"/reconciliation",headers=a["requests"]).json()["assessment"] == "local_preflight_current"
    # A matching payment reference recorded elsewhere after preparation
    # requires reconciliation, never silently retries or creates funds.
    with SessionLocal() as db:
        db.add(PaymentIntent(public_id="legacy-test-payment",merchant_id=a["merchant"],application_id=a["sibling"],
            provider="mpesa",reference="BORROWER-NEW-REFERENCE",amount=Decimal("500"),status="unknown"))
        db.commit()
    assert "existing_reference_requires_reconciliation" in client.get(ROOT+"/"+second_id+"/reconciliation",headers=a["requests"]).json()["blockers"]
    pages = client.get(ROOT,params={"limit":1},headers=a["requests"]).json()
    assert len(pages["items"]) == 1 and pages["next_cursor"]
    page2 = client.get(ROOT,params={"limit":1,"after":pages["next_cursor"]},headers=a["requests"]).json()
    assert len(page2["items"]) == 1 and page2["items"][0]["id"] != pages["items"][0]["id"]
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(LendingMpesaRequest)) == 3
        assert db.scalar(select(func.count()).select_from(PaymentIntent)) == 1
        for model in (Payout, CheckoutSession, PaymentLink, JournalEntry, ProviderTransaction, CollectionDraft, MpesaDirectDisbursementPlan):
            assert db.scalar(select(func.count()).select_from(model)) == 0
        db.get(Application,a["app"]).status = "inactive"
        db.commit()
    assert client.get(ROOT+"/"+second_id,headers=a["requests"]).status_code == 401


def test_lending_request_migration_and_database_constraints(client, monkeypatch):
    """Simulate upgrading from a database without revision 0074's table."""
    import importlib.util
    from pathlib import Path
    import pytest
    from sqlalchemy import inspect
    from database.session import engine
    path = Path(__file__).resolve().parents[1] / "alembic/versions/0074_lending_mpesa_requests.py"
    spec = importlib.util.spec_from_file_location("migration_0074", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with engine.begin() as conn:
        monkeypatch.setattr(migration.op,"get_bind",lambda:conn)
        LendingMpesaRequest.__table__.drop(conn)
        assert not inspect(conn).has_table("lending_mpesa_requests")
        migration.upgrade()
        migration.upgrade()
        assert inspect(conn).has_table("lending_mpesa_requests")
    a, _ = setup()
    response = post(client,a,"disbursement",terms(a,purpose="new_loan"))
    assert response.status_code == 201,response.text
    with SessionLocal() as db:
        original = db.get(LendingMpesaRequest,response.json()["id"])
        # Bypass service to prove the DB open-loan constraint rejects a
        # different reference/key for the same merchant and loan.
        fields = {c.name: getattr(original,c.name) for c in LendingMpesaRequest.__table__.columns
                  if c.name not in ("id","created_at","updated_at")}
        fields.update(reference="ANOTHER-REQUEST",idempotency_key="different-key")
        with pytest.raises(IntegrityError):
            with db.begin_nested():
                db.add(LendingMpesaRequest(**fields))
                db.flush()
    with engine.begin() as conn:
        monkeypatch.setattr(migration.op,"get_bind",lambda:conn)
        with pytest.raises(RuntimeError,match="Refusing to erase"):
            migration.downgrade()


def test_lending_events_and_batch_are_local_and_scoped(client):
    import hashlib
    import hmac
    import json
    from database.models import Event, WebhookDelivery, WebhookEndpoint
    from services.webhooks import deliver_once
    a, b = setup()
    with SessionLocal() as db:
        endpoint = WebhookEndpoint(application_id=a["app"], merchant_id=a["merchant"],
            url="https://example.invalid/never-send", signing_secret_hash="fixture", secret_ciphertext="invalid")
        db.add(endpoint)
        db.commit()
        endpoint_id = endpoint.id
    body = terms(a, purpose="new_loan")
    first = post(client,a,"disbursement",body).json()
    rid = first["id"]
    assert post(client,a,"disbursement",body).json()["id"] == rid
    for _ in range(2):
        assert client.post(ROOT+"/"+rid+"/cancel",headers=a["requests"],json={"expected_version":0}).status_code == 200
    feed = ROOT+"/events"
    assert client.get(feed,headers=a["headers"]).status_code == 403
    assert client.get(feed,headers=b["requests"]).json()["items"] == []
    page = client.get(feed,headers=a["requests"],params={"limit":1}).json()
    cursor = page["next_before"]
    assert cursor and not page["webhook_delivery_enabled"]
    assert client.get(feed,headers=b["requests"],params={"before":cursor}).status_code == 404
    older = client.get(feed,headers=a["requests"],params={"before":cursor}).json()
    items = page["items"] + older["items"]
    assert len(items) == 2 and older["next_before"] is None
    assert {item["data"]["version"] for item in items} == {0,1}
    for item in items:
        assert item["data"]["request_id"] == rid and not item["data"]["financial_evidence"]
        assert a["customer"] not in json.dumps(item) and a["loan"] not in json.dumps(item)
    url = ROOT+"/webhook-preview"
    assert client.get(url,headers=b["requests"],params={"event_id":cursor}).status_code == 404
    sample = client.get(url,headers=a["requests"],params={"event_id":cursor}).json()
    assert json.loads(sample["body"]) == items[0] and not sample["webhook_delivery_enabled"]
    stamp, digest = sample["headers"]["X-IPB-Signature"].split(",v1=")
    raw = (stamp[2:]+"."+sample["body"]).encode()
    assert hmac.compare_digest(digest,hmac.new(b"ipay-lending-offline-fixture-v1",raw,hashlib.sha256).hexdigest())
    second = post(client,a,"disbursement",{**body,"reference":"another-operation"},"another-key").json()
    foreign = post(client,b,"disbursement",terms(b,purpose="new_loan")).json()
    def batch(ids):
        return client.post(ROOT+"/reconcile-batch",headers=a["requests"],json={"request_ids":ids})
    assert batch([rid,foreign["id"]]).status_code == 404
    assert batch([rid,rid]).status_code == 422
    assert batch([str(uuid4()) for _ in range(21)]).status_code == 422
    result = batch([second["id"],rid]).json()
    assert [i["assessment"] for i in result["items"]] == ["local_preflight_current","cancelled_locally"]
    assert not result["financial_evidence"] and not result["reconciliation_complete"]
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(WebhookDelivery)) == 0
        event = db.scalar(select(Event).where(Event.public_id == cursor))
        delivery = WebhookDelivery(event_id=event.id,webhook_endpoint_id=endpoint_id)
        db.add(delivery); db.flush()
        assert deliver_once(db,delivery).status == "cancelled"
        assert delivery.attempt_count == 0


def test_controlled_delivery_retry_monitor_and_revocation(client, monkeypatch):
    import json
    from datetime import timedelta
    from database.config.config import settings
    from database.models import WebhookDelivery, WebhookEndpoint
    from services import lending_delivery as service
    from services.crypto_service import encrypt_local_secret
    from services.webhooks import deliver_once
    from core.security import sha256_text, webhook_signature
    from utils.helpers import utcnow
    a, b = setup()
    secret = "synthetic-private-webhook-key-001"
    url = "https://receiver.example.invalid/lending"
    with SessionLocal() as db:
        endpoint = WebhookEndpoint(application_id=a["app"], merchant_id=a["merchant"], url=url,
            signing_secret_hash=sha256_text(secret), secret_ciphertext=encrypt_local_secret(secret),
            event_types=list(service.TYPES))
        db.add(endpoint); db.commit()
        config = {"endpoint_id": endpoint.id, "merchant_id": a["merchant"], "url": url,
                  "ipv4": "127.0.0.1", "secret_sha256": sha256_text(secret)}
        monkeypatch.setattr(settings, "LENDING_TEST_WEBHOOKS", {a["app"]: config})
        assert not service.approved(db, a["app"], a["merchant"])
        config["ipv4"] = "8.8.8.8"  # mocked transport only
        assert service.approved(db, a["app"], a["merchant"])
    calls = []
    def fake_send(ip, host, path, body, headers):
        assert (ip, host, path) == ("8.8.8.8", "receiver.example.invalid", "/lending")
        sig = headers["X-IPB-Signature"]
        assert sig == webhook_signature(secret, int(sig.split(",")[0][2:]), body)
        assert json.loads(body)["data"]["money_moved"] is False
        calls.append(headers["X-IPB-Event-ID"])
        return 503 if len(calls) == 1 else 204
    monkeypatch.setattr(service, "_send", fake_send)
    body = terms(a,purpose="new_loan")
    rid = post(client,a,"disbursement",body).json()["id"]
    assert post(client,a,"disbursement",body).json()["id"] == rid
    page = client.get(ROOT+"/events",headers=a["requests"]).json()
    assert page["webhook_delivery_enabled"]
    event_id = page["items"][0]["id"]
    def monitor(company):
        return client.get(ROOT+"/delivery",params={"event_id":event_id},headers=company["requests"])
    assert monitor(b).status_code == 404
    assert monitor(a).json()["status"] == "pending"
    with SessionLocal() as db:
        row = db.scalars(select(WebhookDelivery)).one()
        assert deliver_once(db,row).status == "retrying"
        assert deliver_once(db,row).attempt_count == 1
        row.next_attempt_at = utcnow()-timedelta(seconds=2)
        db.commit()
        assert deliver_once(db,row).status == "delivered"
        assert deliver_once(db,row).attempt_count == 2
    result = monitor(a).json()
    assert result["status"] == "delivered" and result["last_status_code"] == 204
    assert secret not in str(result) and url not in str(result)
    assert client.post(ROOT+"/"+rid+"/cancel",headers=a["requests"],json={"expected_version":0}).status_code == 200
    monkeypatch.setattr(settings, "LENDING_TEST_WEBHOOKS", {})
    with SessionLocal() as db:
        row = db.scalars(select(WebhookDelivery).where(WebhookDelivery.status=="pending")).one()
        assert deliver_once(db,row).status == "cancelled" and row.attempt_count == 0
    assert calls == [event_id,event_id]
