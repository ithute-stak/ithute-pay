"""Real Python SDK -> in-process FastAPI -> disposable DB. No external services."""
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import func, select

from database.config.config import settings
from database.models import (
    CheckoutSession, JournalEntry, LendingMpesaRequest, MerchantCommercialAgreement,
    PaymentIntent, Payout, ProviderConfiguration, ProviderTransaction, WebhookDelivery,
)
from database.session import SessionLocal
from test_lending_mpesa_preflight import setup, terms


@pytest.fixture
def sdk(client, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "packages/sdk-python"))
    from paybridge import client as library

    # Only replace network transport. Auth, signatures, request bytes, routing,
    # error decoding and persistence run through the actual SDK and application.
    monkeypatch.setattr(settings, "REDIS_URL", "")
    monkeypatch.setattr(settings, "API_SIGNATURE_REQUIRED_BY_DEFAULT", True)
    def send(method, url, *, headers, content, params, timeout):
        parsed = httpx.URL(url)
        assert parsed.host == "testserver" and parsed.path.startswith("/api/v1/payments/")
        assert headers["X-IPB-Signature"].startswith("sha256=")
        return client.request(method, parsed.path, headers=headers, content=content, params=params)
    monkeypatch.setattr(library, "httpx", SimpleNamespace(request=send, URL=httpx.URL))
    def connect(company, scope):
        return library.IPayClient(company[scope]["Authorization"].split()[1],
                                  "http://testserver/api/v1", sign_requests=True)
    return connect


def rejected(status, fn, *args, **kwargs):
    from paybridge import IPayError
    with pytest.raises(IPayError) as error:
        fn(*args, **kwargs)
    assert error.value.status_code == status


def assert_offline(expected):
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(LendingMpesaRequest)) == expected
        for model in (JournalEntry, CheckoutSession, Payout, PaymentIntent, ProviderTransaction, WebhookDelivery):
            assert db.scalar(select(func.count()).select_from(model)) == 0


def test_same_identifiers_independent_company_routes_and_recovery(sdk):
    a, b = setup()
    b["loan"] = a["loan"]
    with SessionLocal() as db:
        agreement = db.scalar(select(MerchantCommercialAgreement).where(
            MerchantCommercialAgreement.merchant_id == b["merchant"]))
        agreement.outbound_percentage_fee = Decimal("3")
        db.commit()
    clients = [sdk(c, "requests") for c in (a, b)]
    ids = []
    for company, api, fee in zip((a,b), clients, (1000,1500)):
        payload = terms(company, purpose="new_loan")
        preview = sdk(company, "headers").preview_lending_mpesa_disbursement(payload)
        assert preview["estimated_commission_minor"] == fee
        assert preview["planned_borrower_minor"] == 50000
        assert preview["funding_source"] == "company_own_shortcode"
        create = api.create_lending_mpesa_disbursement_request
        first = create(payload, idempotency_key="shared-key-001")
        assert first["merchant_id"] == company["merchant"] and first["application_id"] == company["app"]
        assert first["estimated_commission_minor"] == fee and not first["money_moved"]
        ids.append(first["id"])
        assert create(payload, idempotency_key="shared-key-001")["id"] == first["id"]
        rejected(409, create, {**payload,"amount_minor":50001}, idempotency_key="shared-key-001")
        rejected(409, create, payload, idempotency_key="replacement-key")
    assert ids[0] != ids[1]
    for i, api in enumerate(clients):
        assert api.recover_lending_mpesa_request("loan-operation-001")["id"] == ids[i]
        rejected(404, api.get_lending_mpesa_request, ids[1-i])
        rejected(404, api.reconcile_lending_mpesa_batch, ids)
        events = api.lending_mpesa_events()["items"]
        assert [e["data"]["request_id"] for e in events] == [ids[i]]
        rejected(404, clients[1-i].lending_mpesa_delivery, events[0]["id"])
    # Removing A's route must not affect B or silently select a fallback.
    with SessionLocal() as db:
        db.get(ProviderConfiguration, a["profile"]).enabled = False
        db.commit()
    for i, expected in enumerate(("review_required","local_preflight_current")):
        result = clients[i].reconcile_lending_mpesa_batch([ids[i]])
        assert result["items"][0]["assessment"] == expected
        assert not result["financial_evidence"]
    assert_offline(2)


def test_revised_snapshot_requires_review_not_a_second_collection(sdk):
    a, b = setup()
    today = datetime.now(ZoneInfo("Africa/Maseru")).date().isoformat()
    snapshot = dict(customer_id=a["customer"], loan_reference=a["loan"], installment_reference=str(uuid4()),
                    version=1, as_of=today, due_on=today, outstanding_minor=75000,
                    installment_remaining_minor=50000, confirm_synthetic_only=True)
    lender = sdk(a, "collection")
    original = lender.submit_lender_snapshot(snapshot)
    rejected(404, sdk(b, "collection").get_lender_snapshot, a["loan"])
    payload = {**terms(a,purpose="partial_repayment"),"amount_minor":20000,
               "expected_snapshot_version":1,"expected_snapshot_fingerprint":original["fingerprint"]}
    preview = sdk(a, "headers").preview_lending_mpesa_checkout(payload)
    assert preview["planned_collection_minor"] == 20000 and preview["estimated_commission_minor"] == 200
    api = sdk(a, "requests")
    create = api.create_lending_mpesa_checkout_request
    rid = create(payload, idempotency_key="partial-key-001")["id"]
    lender.submit_lender_snapshot({**snapshot,"version":2,"installment_remaining_minor":30000,
                                   "outstanding_minor":55000})
    assert api.reconcile_lending_mpesa_request(rid)["assessment"] == "review_required"
    assert create(payload, idempotency_key="partial-key-001")["id"] == rid
    rejected(409, create, {**payload,"reference":"partial-new"}, idempotency_key="partial-key-002")
    for _ in range(2):
        assert api.cancel_lending_mpesa_request(rid, expected_version=0)["status"] == "cancelled"
    rejected(409, create, {**payload,"reference":"partial-new"}, idempotency_key="partial-key-002")
    assert sorted(e["data"]["version"] for e in api.lending_mpesa_events()["items"]) == [0,1]
    assert_offline(1)
