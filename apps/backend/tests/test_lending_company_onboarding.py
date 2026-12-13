"""Reviewed test onboarding must never give one lending company another's access."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient

from core.security import generate_secret, hash_password, sha256_text
from database.models import ApiKey, Application, Merchant, TenantMerchantContract, TenantUserMembership, User
from database.session import SessionLocal
from main import app

DISCOVERY = "payments:capabilities:read"
CAPABILITIES = "/api/v1/payments/capabilities"


def fixtures():
    rows = []
    with SessionLocal() as db:
        master = Merchant(name="Master", slug="lending-master")
        db.add(master)
        db.flush()
        for index in range(2):
            merchant = Merchant(name=f"Company {index}", slug=f"lending-{index}")
            user = User(email=f"lending-{index}@example.com", full_name="Owner",
                        role="merchant_user", password_hash=hash_password("Password123!"))
            db.add_all([merchant, user])
            db.flush()
            contract = TenantMerchantContract(master_merchant_id=master.id, tenant_merchant_id=merchant.id,
                status="approved", kyc_status="verified", custody_mode="own_shortcode")
            application = Application(merchant_id=merchant.id, name="Lending test", environment="test", status="inactive")
            sibling = Application(merchant_id=merchant.id, name="Second test", environment="test", status="inactive")
            live = Application(merchant_id=merchant.id, name="Live", environment="live", status="inactive")
            db.add_all([contract, application, sibling, live,
                TenantUserMembership(user_id=user.id, merchant_id=merchant.id, role="owner", status="active")])
            db.flush()
            rows.append(dict(merchant=merchant.id, application=application.id, sibling=sibling.id,
                             live=live.id, contract=contract.id, external=str(uuid4()), email=user.email))
        db.commit()
    return rows


def admin_base(company, application=None):
    return f"/api/v1/admin/lending/merchants/{company['merchant']}/applications/{application or company['application']}"


def tenant_base(company):
    return f"/api/v1/tenant-portal/merchants/{company['merchant']}/applications/{company['application']}"


def binding_data(company):
    return {"platform": "loanhub", "external_company_id": company["external"], "confirm_test_only": True}


def csrf(client):
    return {"X-CSRF-Token": client.cookies.get("ipb_csrf", "")}


def owner(company):
    client = TestClient(app)
    response = client.post("/api/v1/auth/login", json={"email": company["email"], "password": "Password123!"})
    assert response.status_code == 200, response.text
    return client


def stage(client, company, scope=DISCOVERY):
    result = client.post(tenant_base(company) + "/test-credentials", headers=csrf(client),
                         json={"name": "Company key", "scopes": [scope], "validity_days": 7})
    assert result.status_code == 201, result.text
    assert result.headers["Cache-Control"] == "no-store"
    return result.json()


def headers(key):
    return {"Authorization": "Bearer " + key}


def activate(client, company, binding_id):
    return client.post(admin_base(company) + "/activate-test", headers=csrf(client),
                       json={"binding_id": binding_id, "confirm_test_only": True})


def bind(client, company):
    response = client.post(admin_base(company) + "/binding", headers=csrf(client), json=binding_data(company))
    assert response.status_code == 201, response.text
    assert response.json()["test_api_enabled"] is False
    return response.json()["binding"]["id"]


def test_company_identity_is_unique_immutable_and_reviewed(client, admin_token):
    a, b = fixtures()
    api = TestClient(app)
    tenant_a, tenant_b = owner(a), owner(b)
    assert tenant_a.post(admin_base(a) + "/binding", headers=csrf(tenant_a),
                         json=binding_data(a)).status_code == 403
    assert client.post(admin_base(a, b["application"]) + "/binding", headers=csrf(client),
                       json=binding_data(a)).status_code == 404
    assert client.post(admin_base(a, a["live"]) + "/binding", headers=csrf(client),
                       json=binding_data(a)).status_code == 409
    a_binding = bind(client, a)
    assert client.post(admin_base(a) + "/binding", headers=csrf(client), json=binding_data(a)).status_code == 200
    assert client.post(admin_base(a) + "/binding", headers=csrf(client), json=binding_data(b)).status_code == 409
    assert client.post(admin_base(b) + "/binding", headers=csrf(client), json=binding_data(a)).status_code == 409
    assert client.post(admin_base(a, a["sibling"]) + "/binding", headers=csrf(client),
                       json=binding_data(b)).status_code == 409
    b_binding = bind(client, b)
    assert activate(client, a, a_binding).status_code == 409
    a_key, b_key = stage(tenant_a, a), stage(tenant_b, b)
    assert not a_key["usable"] and not b_key["usable"]
    assert api.get(CAPABILITIES, headers=headers(a_key["secret"])).status_code == 401
    assert activate(client, a, b_binding).status_code == 409
    assert activate(client, a, a_binding).json()["test_api_enabled"] is True
    assert api.get(CAPABILITIES, headers=headers(b_key["secret"])).status_code == 401
    assert activate(client, b, b_binding).json()["test_api_enabled"] is True
    for company, key in [(a, a_key), (b, b_key)]:
        result = api.get(CAPABILITIES, headers=headers(key["secret"]))
        assert result.status_code == 200, result.text
        data = result.json()
        assert data["merchant_id"] == company["merchant"]
        assert data["application_id"] == company["application"]
        assert data["lending_company"]["external_company_id"] == company["external"]
        assert data["lending_company"]["execution_authorized"] is False
        assert data["lending_company"]["live_enabled"] is False
        assert api.post("/api/v1/payouts", headers=headers(key["secret"]), json={}).status_code == 403
    assert tenant_a.get(tenant_base(b) + "/credentials").status_code == 404
    rows = tenant_a.get(f"/api/v1/tenant-portal/merchants/{a['merchant']}/applications").json()
    assert next(row for row in rows if row["id"] == a["application"])["reviewed_test_access"] is True

    extra = stage(tenant_a, a, "events:read")
    assert extra["usable"] is True
    replacement = tenant_a.post(tenant_base(a) + f"/credentials/{a_key['id']}/rotate", headers=csrf(tenant_a))
    assert replacement.status_code == 201, replacement.text
    assert replacement.json()["usable"] is True
    assert api.get(CAPABILITIES, headers=headers(a_key["secret"])).status_code == 401
    assert api.get(CAPABILITIES, headers=headers(replacement.json()["secret"])).status_code == 200
    disabled = tenant_a.post(tenant_base(a) + "/disable", headers=csrf(tenant_a))
    assert disabled.status_code == 200, disabled.text
    assert api.get(CAPABILITIES, headers=headers(replacement.json()["secret"])).status_code == 401
    assert api.get(CAPABILITIES, headers=headers(b_key["secret"])).status_code == 200
    assert client.get(admin_base(a) + "/binding").json()["binding"]["status"] == "disabled"
    assert activate(client, a, a_binding).status_code == 409


def test_activation_and_runtime_fail_closed(client, admin_token):
    a, _ = fixtures()
    tenant = owner(a)
    api = TestClient(app)
    binding = bind(client, a)
    key = stage(tenant, a)
    secret = generate_secret("ipb_test_", 32)
    with SessionLocal() as db:
        unsafe = ApiKey(application_id=a["application"], name="Unsafe", prefix=secret[:16],
                        last4=secret[-4:], secret_hash=sha256_text(secret), scopes=["*"],
                        expires_at=datetime.now(timezone.utc)+timedelta(days=1))
        db.add(unsafe)
        db.commit()
        unsafe_id = unsafe.id
    assert activate(client, a, binding).status_code == 409
    assert tenant.post(tenant_base(a) + f"/credentials/{unsafe_id}/revoke", headers=csrf(tenant)).status_code == 200
    assert activate(client, a, binding).status_code == 200
    with SessionLocal() as db:
        db.get(ApiKey, unsafe_id).revoked_at = None
        db.commit()
    assert api.get(CAPABILITIES, headers=headers(secret)).status_code == 403
    with SessionLocal() as db:
        db.get(TenantMerchantContract, a["contract"]).expires_at = datetime.now(timezone.utc)-timedelta(days=1)
        db.commit()
    assert api.get(CAPABILITIES, headers=headers(key["secret"])).status_code == 403
    assert tenant.post(tenant_base(a) + "/test-credentials", headers=csrf(tenant),
                       json={"name": "Denied", "scopes": [DISCOVERY]}).status_code == 409


def test_additive_migration_creates_binding_table_and_refuses_destructive_rollback(client, admin_token, monkeypatch):
    """Exercise the missing-table upgrade path, not just fresh metadata bootstrap."""
    import importlib.util
    from pathlib import Path
    import pytest
    from sqlalchemy import inspect
    from database.models import LendingCompanyBinding, LendingMpesaRequest
    from database.session import engine

    path = Path(__file__).resolve().parents[1] / "alembic/versions/0073_lending_company_binding.py"
    spec = importlib.util.spec_from_file_location("migration_0073", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with engine.begin() as conn:
        monkeypatch.setattr(migration.op, "get_bind", lambda: conn)
        LendingMpesaRequest.__table__.drop(conn)
        LendingCompanyBinding.__table__.drop(conn)
        assert not inspect(conn).has_table("lending_company_bindings")
        migration.upgrade()
        migration.upgrade()  # Already present after metadata bootstrap is also valid.
        assert inspect(conn).has_table("lending_company_bindings")
        LendingMpesaRequest.__table__.create(conn)
    a, _ = fixtures()
    bind(client, a)
    with engine.begin() as conn:
        monkeypatch.setattr(migration.op, "get_bind", lambda: conn)
        with pytest.raises(RuntimeError, match="Refusing to erase"):
            migration.downgrade()


def test_dashboard_scope_redaction_and_subscription_shutdown(client, admin_token):
    from database.models import Event, WebhookEndpoint, WebhookDelivery
    from services.lending_request_events import TYPES
    a,b = fixtures()
    portal = owner(a)
    path = tenant_base(a)+"/integration"
    assert portal.get(path).status_code == 404
    bind(client,a)
    key = stage(portal,a)
    with SessionLocal() as db:
        def endpoint(company, types):
            row = WebhookEndpoint(application_id=company["application"], merchant_id=company["merchant"],
                event_types=types, url="https://private.invalid/hook", signing_secret_hash="private-hash",
                secret_ciphertext="private-cipher")
            db.add(row); db.flush()
            return row.id
        own, foreign, generic = endpoint(a,list(TYPES)), endpoint(b,list(TYPES)), endpoint(a,[])
        for company, identifier in [(a,"evt_own"),(b,"evt_foreign")]:
            e = Event(application_id=company["application"], merchant_id=company["merchant"],
                      public_id=identifier, event_type=TYPES[0], data_json={"private":"private-payload"})
            db.add(e); db.flush()
            db.add(WebhookDelivery(event_id=e.id, webhook_endpoint_id=own if company == a else foreign,
                status="retrying", attempt_count=1, last_status_code=503, last_error="private-error"))
        db.commit()
    response = portal.get(path)
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    report = response.json()
    assert report["keys"][DISCOVERY] == 1 and not report["reviewed"] and not report["delivery_enabled"]
    assert report["subscriptions"] == [{"id":own,"state":"unapproved"}]
    assert len(report["history"]) == 1 and report["history"][0]["http_status"] == 503
    assert all(value not in response.text for value in ("private",key["secret"],"evt_foreign",foreign,generic))
    assert portal.get(tenant_base(b)+"/integration").status_code in (403,404)
    def stop(eid):
        return portal.post(path+"/subscriptions/"+eid+"/disable",headers=csrf(portal))
    assert stop(generic).status_code == stop(foreign).status_code == 404
    assert stop(own).status_code == stop(own).status_code == 200
    assert portal.get(path).json()["subscriptions"][0]["state"] == "disabled"
    with SessionLocal() as db:
        member = db.query(TenantUserMembership).filter_by(merchant_id=a["merchant"]).one()
        member.role = "developer"; db.commit()
        assert portal.get(path).status_code == 200 and stop(own).status_code == 403
        member.role = "viewer"; db.commit()
        assert portal.get(path).status_code == 403
