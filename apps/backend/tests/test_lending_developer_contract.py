"""Two-company integration recovery tests; no external calls or financial writes."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select

from core.developer_scopes import RECOVERY_PATH, RECOVERY_SCOPE
from core.security import generate_secret, sha256_text
from database.models import (
    ApiKey, Application, CheckoutSession, IdempotencyRecord, Mandate, MandateCharge,
    Merchant, PaymentIntent, PaymentLink, Payout, ProviderTransaction, Reversal,
    TenantMerchantContract, Transfer,
)
from database.schemas.mandates import MandateChargeCreate
from database.schemas.payments import ReversalCreate
from database.session import SessionLocal
from main import app
from routers.tenant_credentials import _safe_scopes
from services.lending_integration_contract import lending_integration_contract
from services.payment_recovery import RECOVERY_MODELS
from utils.helpers import json_hash


def _credential(db, app, scopes, prefix=None):
    secret = generate_secret(prefix or f"ipb_{app.environment}_", 32)
    row = ApiKey(application_id=app.id, name="synthetic", prefix=secret[:16],
                 last4=secret[-4:], secret_hash=sha256_text(secret), scopes=scopes)
    db.add(row)
    db.flush()
    return secret, row.id


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def _recover(client, token, kind, key="same-key"):
    return client.post(RECOVERY_PATH, headers=_headers(token),
                       json={"resource_type": kind, "idempotency_key": key})


def _record(db, app, kind, row, key="same-key", request_hash="a"*64):
    db.add(row)
    db.flush()
    db.add(IdempotencyRecord(application_id=app.id, key=key,
                             operation=RECOVERY_MODELS[kind][0], resource_type=kind,
                             resource_id=row.id, request_hash=request_hash,
                             response_json={"private": "NEVER_RETURN_STORED_RESPONSE"}))
    db.flush()


def _resources(db, application, suffix):
    ownership = dict(merchant_id=application.merchant_id, application_id=application.id)
    common = dict(**ownership, amount=Decimal("23.45"), currency="LSL", reference="private-loan")
    data = {
        "payment_intent": PaymentIntent(public_id=f"pi_{suffix}", customer_phone="26650000000", **common),
        "payout": Payout(public_id=f"po_{suffix}", destination_phone="26650000000", **common),
        "checkout_session": CheckoutSession(public_id=f"cs_{suffix}", token=f"secret_checkout_{suffix}", **common),
        "payment_link": PaymentLink(public_id=f"plink_{suffix}", token=f"secret_link_{suffix}", **common),
        "transfer": Transfer(public_id=f"tr_{suffix}", receiver_party_code="123456", **common),
        "mandate": Mandate(public_id=f"mand_{suffix}", customer_phone="26650000000",
                           third_party_reference="PRIVATE", msisdn_token="NEVER_RETURN_TOKEN", **ownership),
    }
    for kind, row in data.items():
        _record(db, application, kind, row)
    charge = MandateCharge(public_id=f"mc_{suffix}", mandate_id=data["mandate"].id, **common)
    _record(db, application, "mandate_charge", charge)
    transaction = ProviderTransaction(**ownership, resource_type="payment_intent",
        resource_id=data["payment_intent"].id, provider="mpesa", direction="inbound",
        amount=Decimal("23.45"), currency="LSL", transaction_reference=f"tx_{suffix}",
        third_party_conversation_id=f"conv_{suffix}", status="unknown")
    db.add(transaction)
    db.flush()
    reversal = Reversal(public_id=f"rv_{suffix}", provider_transaction_id=transaction.id,
                        amount=Decimal("23.45"), reason="synthetic", **ownership)
    _record(db, application, "reversal", reversal)
    data.update(mandate_charge=charge, reversal=reversal)
    return data


@pytest.fixture
def companies():
    with SessionLocal() as db:
        master = Merchant(name="Master", slug="recovery-master")
        a = Merchant(name="Alpha", slug="recovery-a")
        b = Merchant(name="Beta", slug="recovery-b")
        db.add_all([master, a, b])
        db.flush()
        for company in (a, b):
            db.add(TenantMerchantContract(master_merchant_id=master.id,
                tenant_merchant_id=company.id, status="approved", kyc_status="verified",
                custody_mode="own_shortcode"))
        applications = [
            Application(merchant_id=a.id, name="Alpha test", environment="test"),
            Application(merchant_id=b.id, name="Beta test", environment="test"),
            Application(merchant_id=a.id, name="Alpha sibling", environment="test"),
            Application(merchant_id=a.id, name="Alpha live", environment="live"),
            Application(merchant_id=master.id, name="Legacy live", environment="live"),
        ]
        db.add_all(applications)
        db.flush()
        result = []
        for index, application in enumerate(applications):
            token, kid = _credential(db, application, [RECOVERY_SCOPE])
            records = _resources(db, application, str(index))
            result.append({"token": token, "key": kid, "app": application.id,
                           "merchant": application.merchant_id,
                           "ids": {kind: row.public_id for kind, row in records.items()}})
        db.commit()
        return result


def test_recovery_is_company_application_and_operation_scoped(client, companies):
    for company in companies[:3]:
        for kind, public_id in company["ids"].items():
            response = _recover(client, company["token"], kind)
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["public_id"] == public_id
            assert body["merchant_id"] == company["merchant"]
            assert body["application_id"] == company["app"]
            assert body["resource_type"] == kind
            assert body["provider_queried"] is body["financial_evidence"] is body["retry_authorized"] is False
            assert response.headers["cache-control"] == "no-store"
            assert "NEVER_RETURN" not in response.text and "private-loan" not in response.text
            assert "secret_checkout" not in response.text and "secret_link" not in response.text
            assert "26650000000" not in response.text
            if kind == "mandate_charge":
                assert body["parent_id"] == company["ids"]["mandate"]
    assert _recover(client, companies[0]["token"], "payout", "missing-key").status_code == 404
    # Tenant live credentials remain locked; explicitly scoped legacy live
    # credentials may read their own local records only.
    assert _recover(client, companies[3]["token"], "payout").status_code == 403
    assert _recover(client, companies[4]["token"], "payout").status_code == 200
    for company in companies:
        assert client.post("/api/v1/payouts", headers=_headers(company["token"]), json={}).status_code == 403


def test_recovery_rejects_wrong_scope_inactive_expired_and_cross_bound_record(client, companies):
    alpha, beta = companies[:2]
    with SessionLocal() as db:
        row = db.scalar(select(IdempotencyRecord).where(IdempotencyRecord.application_id == beta["app"],
                        IdempotencyRecord.operation == "payout.create"))
        db.add(IdempotencyRecord(application_id=alpha["app"], operation="payout.create",
            key="corrupt-binding", resource_type="payout", request_hash="b"*64,
            resource_id=row.resource_id, response_json={}))
        app_row = db.get(Application, alpha["app"])
        wildcard, _ = _credential(db, app_row, ["*"])
        combined, _ = _credential(db, app_row, [RECOVERY_SCOPE, "events:read"])
        mismatch, _ = _credential(db, app_row, [RECOVERY_SCOPE], "ipb_live_")
        db.commit()
    assert _recover(client, alpha["token"], "payout", "corrupt-binding").status_code == 404
    for token in (wildcard, combined, mismatch):
        assert _recover(client, token, "payout").status_code == 403
    assert _recover(client, alpha["token"], "not_a_resource").status_code == 422
    with SessionLocal() as db:
        contract = db.scalar(select(TenantMerchantContract).where(
            TenantMerchantContract.tenant_merchant_id == alpha["merchant"]))
        contract.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
        db.commit()
    assert _recover(client, alpha["token"], "payout").status_code == 403
    with SessionLocal() as db:
        db.get(ApiKey, beta["key"]).revoked_at = datetime.now(timezone.utc)
        db.get(Application, companies[2]["app"]).status = "inactive"
        db.commit()
    assert _recover(client, beta["token"], "payout").status_code == 401
    assert _recover(client, companies[2]["token"], "payout").status_code == 401


def test_manifest_routes_exist_and_no_tenant_execution_is_advertised():
    contract = lending_integration_contract()
    paths = app.openapi()["paths"]
    assert not contract["tenant_live_enabled"]
    assert _safe_scopes({RECOVERY_SCOPE})
    assert not _safe_scopes({RECOVERY_SCOPE, "events:read"})
    for operation in contract["operations"]:
        assert operation["method"].lower() in paths[operation["endpoint"]], operation
        assert operation["execution_authorized"] is False
        if operation["tenant_availability"] != "existing_api_tenant_locked":
            assert _safe_scopes({operation["required_scope"]})


def test_idempotent_charge_and_reversal_cannot_replay_against_a_different_parent(client, merchant_api_key):
    # Existing, authorized non-tenant keys retain their prior replay behavior
    # for the same parent; a different parent must never return the first result.
    charge_payload = {"amount": "10.00", "reference": "fixture"}
    reversal_payload = {"amount": "10.00", "reason": "fixture"}
    with SessionLocal() as db:
        application = db.scalar(select(Application).join(ApiKey).where(
            ApiKey.secret_hash == sha256_text(merchant_api_key)))
        owner = dict(application_id=application.id, merchant_id=application.merchant_id)
        first = Mandate(public_id="mand_first", customer_phone="26650000000", third_party_reference="A", **owner)
        second = Mandate(public_id="mand_second", customer_phone="26650000000", third_party_reference="B", **owner)
        db.add_all([first, second]); db.flush()
        _record(db, application, "mandate_charge", MandateCharge(public_id="mc_first", mandate_id=first.id,
            amount=Decimal("10.00"), currency="LSL", reference="fixture", **owner),
            request_hash=json_hash(MandateChargeCreate(**charge_payload).model_dump()))
        txs = []
        for i in range(2):
            tx = ProviderTransaction(**owner, resource_type="payment_intent", resource_id=first.id,
                provider="mpesa", direction="inbound", amount=Decimal("10.00"), currency="LSL",
                transaction_reference=f"fixture{i}", third_party_conversation_id=f"fixture{i}")
            db.add(tx); db.flush(); txs.append(tx.id)
        _record(db, application, "reversal", Reversal(public_id="rev_first", provider_transaction_id=txs[0],
            amount=Decimal("10.00"), reason="fixture", **owner),
            request_hash=json_hash(ReversalCreate(**reversal_payload).model_dump()))
        db.commit()
    headers = {**_headers(merchant_api_key), "Idempotency-Key": "same-key"}
    for path, payload, expected in [
        ("/mandates/mand_first/charges", charge_payload, 201),
        ("/mandates/mand_second/charges", charge_payload, 409),
        (f"/transactions/{txs[0]}/reversals", reversal_payload, 201),
        (f"/transactions/{txs[1]}/reversals", reversal_payload, 409),
    ]:
        r = client.post("/api/v1" + path, headers=headers, json=payload)
        assert r.status_code == expected, r.text
