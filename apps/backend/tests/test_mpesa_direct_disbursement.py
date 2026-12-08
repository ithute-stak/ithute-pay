"""Direct B2C plans are scoped, duplicate-safe and never dispatch or post money."""
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select
from database.models import (
    Application, JournalEntry, Merchant, MerchantCommercialAgreement, MpesaDirectDisbursementPlan,
    Payout, PlatformMerchantSettings, ProviderConfiguration, ProviderTransaction,
    TenantMerchantContract, TenantProviderAccount, User,
)
from database.session import SessionLocal
from core.security import hash_password


def setup(client):
    with SessionLocal() as db:
        master = Merchant(name="Master", slug="b2c-master")
        company = Merchant(name="Company", slug="b2c-company")
        other = Merchant(name="Other", slug="b2c-other")
        db.add_all([master, company, other]); db.flush()
        db.add(PlatformMerchantSettings(merchant_id=master.id, active=True))
        db.add(TenantMerchantContract(master_merchant_id=master.id, tenant_merchant_id=company.id,
            custody_mode="own_shortcode", status="approved", kyc_status="verified"))
        db.add(MerchantCommercialAgreement(merchant_id=company.id, status="approved", version=1,
            effective_at=datetime(2020, 1, 1, tzinfo=timezone.utc), outbound_percentage_fee=Decimal("2")))
        apps = [Application(merchant_id=company.id, name="Sandbox", environment="test"),
                Application(merchant_id=company.id, name="Sandbox 2", environment="test"),
                Application(merchant_id=other.id, name="Other", environment="test")]
        db.add_all(apps); db.flush()
        for app in apps[:2]:
            db.add(ProviderConfiguration(merchant_id=company.id, application_id=app.id,
                provider="mpesa", environment="sandbox", mode="live", enabled=True,
                service_provider_code="111111", origin="https://company.example",
                api_key_ciphertext="fake-company-key", public_key="fake-public-key",
                metadata_json={"capabilities":{"payout":True}}))
        for m, code in ((master, "999999"), (company, "111111")):
            db.add(TenantProviderAccount(merchant_id=m.id, provider="mpesa", environment="sandbox",
                shortcode=code, ownership_status="verified", enabled=True))
        db.add(User(email="b2c-reviewer@example.com", full_name="Reviewer", role="platform_admin",
                    password_hash=hash_password("Password123!")))
        ids = (company.id, *(app.id for app in apps))
        db.commit()
    client.cookies.clear()
    auth = client.post("/api/v1/auth/login", json={"email":"b2c-reviewer@example.com","password":"Password123!"})
    assert auth.status_code == 200, auth.text
    return (*ids, {"Authorization":f"Bearer {auth.json()['access_token']}"})


def path(company, app):
    return f"/api/v1/admin/merchant-network/tenants/{company}/mpesa-profiles/{app}/disbursement-"


def body(**extra):
    return {"amount_minor":10000,"source_reference":"loan-001-disbursement-1","beneficiary_reference":"customer-001",**extra}


def test_company_funded_plan_and_independent_review(client, admin_token):
    company, app, app2, foreign, reviewer = setup(client)
    creator = {"Authorization":f"Bearer {admin_token}"}
    root = path(company, app)
    response = client.post(root+"preview", headers=creator, json=body())
    assert response.status_code == 200, response.text
    p = response.json()
    assert p["configuration_checks_passed"], p
    assert p["sender_shortcode"] == "111111" and p["sender_credential_scope"] == "company_application"
    assert p["planned_borrower_amount_minor"] == 10000 and p["estimated_commission_minor"] == 200
    assert p["provider_cost_minor"] is None and not p["funding_available_verified"]
    assert p["illustrative_commission_journal"] == [
        {"account_code":"1020","debit_minor":200,"credit_minor":0},
        {"account_code":"4000","debit_minor":0,"credit_minor":200}]
    assert "fake-" not in response.text
    response = client.post(root+"plans", headers=creator, json=body(idempotency_key="disburse-1"))
    assert response.status_code == 201, response.text
    row = response.json()
    assert row["status"] == "pending_review"
    assert client.post(root+"plans", headers=creator, json=body(idempotency_key="disburse-1")).json()["id"] == row["id"]
    assert client.post(root+"plans", headers=creator, json=body(idempotency_key="disburse-1",amount_minor=10001)).status_code == 409
    assert client.post(path(company,app2)+"plans", headers=creator, json=body(idempotency_key="disburse-2")).status_code == 409
    assert client.get(path(company,foreign)+"plans", headers=creator).status_code == 404
    review = root+"plans/"+row["id"]+"/review"
    decision = {"approve":True,"evidence_reference":"review-evidence-1"}
    assert client.post(review, headers=creator, json=decision).status_code == 409
    response = client.post(review, headers=reviewer, json=decision)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "approved_plan"
    for key in ("funding_available_verified","beneficiary_verified","journal_posted","live_execution_authorized","money_moved"):
        assert response.json()[key] is False
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(MpesaDirectDisbursementPlan)) == 1
        for model in (Payout, ProviderTransaction, JournalEntry):
            assert db.scalar(select(func.count()).select_from(model)) == 0


def test_changed_terms_and_existing_payout_block_approval(client, admin_token):
    company, app, app2, _, reviewer = setup(client)
    creator = {"Authorization":f"Bearer {admin_token}"}
    root = path(company,app)
    response = client.post(root+"plans", headers=creator, json=body(idempotency_key="disburse-1"))
    assert response.status_code == 201, response.text
    row = response.json()
    with SessionLocal() as db:
        agreement = db.scalar(select(MerchantCommercialAgreement))
        agreement.outbound_percentage_fee = Decimal("3")
        db.add(Payout(public_id="legacy-1", merchant_id=company, application_id=app2, amount=Decimal("25"),
            currency="LSL", provider="mpesa", destination_phone="26650000000", reference="LOAN-002",
            status="unknown"))
        db.commit()
    assert client.post(root+"plans/"+row["id"]+"/review", headers=reviewer,
        json={"approve":True,"evidence_reference":"evidence-2"}).status_code == 409
    response = client.post(root+"preview", headers=creator, json=body(source_reference="loan-002"))
    assert "existing_payout_reference" in response.json()["configuration_blockers"]
    assert client.post(root+"plans", headers=creator, json=body(source_reference="loan-002",idempotency_key="disburse-2")).status_code == 409
    assert client.post(root+"plans/"+row["id"]+"/review", headers=reviewer,
        json={"approve":False,"evidence_reference":"evidence-2"}).json()["status"] == "rejected"
    assert client.post(root+"plans", headers=creator, json=body(idempotency_key="disburse-3")).status_code == 409
