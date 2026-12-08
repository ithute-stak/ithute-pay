"""Direct B2B records are durable, independently reviewed, and never financial."""
from sqlalchemy import func, select
from database.models import (
    Application, AuditLog, GatewayProviderConfiguration, JournalEntry, Merchant,
    MerchantCommercialAgreement, MpesaDirectB2BRequest, PlatformMerchantSettings,
    ProviderConfiguration, ProviderTransaction, TenantMerchantContract, TenantProviderAccount, Transfer, User,
)
from database.session import SessionLocal
from core.security import hash_password


def setup(client):
    with SessionLocal() as db:
        master = Merchant(name="Master", slug="request-master")
        company = Merchant(name="Company", slug="request-company")
        other = Merchant(name="Other", slug="request-other")
        db.add_all([master, company, other]); db.flush()
        db.add(PlatformMerchantSettings(merchant_id=master.id, active=True))
        db.add(TenantMerchantContract(master_merchant_id=master.id, tenant_merchant_id=company.id,
            custody_mode="own_shortcode", status="approved", kyc_status="verified"))
        db.add(MerchantCommercialAgreement(merchant_id=company.id, status="approved", currency="LSL", version=1))
        app = Application(merchant_id=company.id, name="Sandbox", environment="test")
        app2 = Application(merchant_id=company.id, name="Second sandbox", environment="test")
        foreign = Application(merchant_id=other.id, name="Foreign", environment="test")
        db.add_all([app, app2, foreign]); db.flush()
        for entry in (app, app2):
            db.add(ProviderConfiguration(merchant_id=company.id, application_id=entry.id,
                provider="mpesa", environment="sandbox", mode="live", enabled=True,
                service_provider_code="111111", origin="https://company.example",
                api_key_ciphertext="fake-company-key", public_key="fake-public-key",
                metadata_json={"capabilities":{"transfer":True}}))
        db.add(GatewayProviderConfiguration(provider="mpesa", environment="sandbox", mode="live",
            enabled=True, active=True, service_provider_code="999999", origin="https://master.example",
            api_key_ciphertext="fake-master-key", public_key="fake-master-public",
            metadata_json={"capabilities":{"transfer":True}}))
        for m, code in ((master, "999999"), (company, "111111")):
            db.add(TenantProviderAccount(merchant_id=m.id, provider="mpesa", environment="sandbox",
                shortcode=code, ownership_status="verified", enabled=True))
        db.add(User(email="b2b-reviewer@example.com", full_name="B2B reviewer", role="platform_admin",
                    password_hash=hash_password("Password123!")))
        ids = (company.id, app.id, app2.id, foreign.id)
        db.commit()
    client.cookies.clear()
    response = client.post("/api/v1/auth/login", json={"email":"b2b-reviewer@example.com", "password":"Password123!"})
    assert response.status_code == 200, response.text
    return (*ids, {"Authorization": f"Bearer {response.json()['access_token']}"})


def url(company, app):
    return f"/api/v1/admin/merchant-network/tenants/{company}/mpesa-profiles/{app}/b2b-requests"


def body(**extra):
    return {"direction":"company_to_master", "purpose":"commission_payment", "amount_minor":1500,
            "source_reference":"statement-001", "idempotency_key":"request-0001", **extra}


def test_durable_idempotent_request_and_independent_approval(client, admin_token):
    company, app, app2, foreign, reviewer = setup(client)
    creator = {"Authorization":f"Bearer {admin_token}"}
    path = url(company, app)
    assert client.get(path, headers=creator).json() == []
    first = client.post(path, headers=creator, json=body())
    assert first.status_code == 201, first.text
    record = first.json()
    assert record["status"] == "pending_review"
    assert record["source_reference"] == "STATEMENT-001"
    assert not record["money_moved"] and not record["live_execution_authorized"]
    assert "fake-" not in first.text
    replay = client.post(path, headers=creator, json=body(source_reference="STATEMENT-001"))
    assert replay.status_code == 201 and replay.json()["id"] == record["id"]
    assert client.post(path, headers=creator, json=body(amount_minor=1501)).status_code == 409
    assert client.post(url(company, app2), headers=creator, json=body(idempotency_key="request-0002")).status_code == 409
    assert client.get(url(company, foreign), headers=creator).status_code == 404
    review = path + "/" + record["id"] + "/review"
    decision = {"approve":True, "evidence_reference":"commission-evidence-001"}
    assert client.post(review, headers=creator, json=decision).status_code == 409
    result = client.post(review, headers=reviewer, json=decision)
    assert result.status_code == 200, result.text
    approved = result.json()
    assert approved["status"] == "approved_plan"
    assert approved["requested_by"] != approved["reviewed_by"]
    assert approved["review_snapshot"]["configuration_checks_passed"]
    assert approved["review_snapshot"]["profile_bindings"]["company"]["profile_id"]
    assert not approved["fee_payable_verified"] and not approved["funding_available_verified"]
    assert not approved["live_execution_authorized"] and not approved["money_moved"]
    assert client.post(review, headers=reviewer, json=decision).json()["status"] == "approved_plan"
    assert client.post(review, headers=reviewer, json={**decision, "approve":False}).status_code == 409
    assert client.post(url(company, app2) + "/" + record["id"] + "/review", headers=reviewer, json=decision).status_code == 404
    assert len(client.get(path, headers=creator).json()) == 1
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(MpesaDirectB2BRequest)) == 1
        assert db.scalar(select(func.count()).select_from(AuditLog).where(
            AuditLog.resource_id == record["id"], AuditLog.action.in_(("mpesa_direct_b2b.requested", "mpesa_direct_b2b.reviewed"))
        )) == 2
        for model in (ProviderTransaction, Transfer, JournalEntry):
            assert db.scalar(select(func.count()).select_from(model)) == 0


def test_changed_or_disabled_profile_cannot_be_approved_and_rejected_ref_stays_reserved(client, admin_token):
    company, app, app2, _, reviewer = setup(client)
    creator = {"Authorization":f"Bearer {admin_token}"}
    path = url(company, app)
    first = client.post(path, headers=creator, json=body(purpose="funding_transfer", direction="master_to_company"))
    assert first.status_code == 201, first.text
    record = first.json()
    with SessionLocal() as db:
        cfg = db.scalar(select(ProviderConfiguration).where(ProviderConfiguration.application_id == app))
        cfg.enabled = False
        cfg.mode = "disabled"
        db.commit()
    review = path + "/" + record["id"] + "/review"
    assert client.post(review, headers=reviewer, json={"approve":True, "evidence_reference":"evidence-1"}).status_code == 409
    rejected = client.post(review, headers=reviewer, json={"approve":False, "evidence_reference":"evidence-1"})
    assert rejected.status_code == 200 and rejected.json()["status"] == "rejected"
    assert client.post(url(company, app2), headers=creator, json=body(purpose="funding_transfer",
        direction="master_to_company", idempotency_key="new-key-111")).status_code == 409
    client.cookies.clear()
    assert client.get(path).status_code == 401
