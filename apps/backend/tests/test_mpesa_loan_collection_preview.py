"""Test-only M-PESA batch planning uses persisted scoped evidence, never charges."""
from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from database.base import Base
from database.config.config import settings
from database.models import (Application, ApiKey, Merchant, MerchantCommercialAgreement,
    PlatformMerchantSettings, ProviderConfiguration, TenantMerchantContract,
    TenantProviderAccount, Mandate, MandateCharge, PaymentIntent, JournalEntry, ProviderTransaction)
from database.session import get_db
from routers.collections import router
from services.payment_customers import register_customer
from services.security_service import sha256_text


def test_mpesa_batch_scoped_read_only(monkeypatch):
    monkeypatch.setattr(settings, "API_SIGNATURE_REQUIRED_BY_DEFAULT", False)
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    today = datetime.now(ZoneInfo("Africa/Maseru")).date()
    tokens = ["ipb_test_"+c*40 for c in ("a", "b", "c")]
    with Session(engine) as db:
        master, company = Merchant(name="Master", slug="batch-master"), Merchant(name="Company", slug="batch-company")
        db.add_all([master, company]); db.flush()
        db.add(PlatformMerchantSettings(merchant_id=master.id, active=True))
        db.add(TenantMerchantContract(master_merchant_id=master.id, tenant_merchant_id=company.id,
            custody_mode="own_shortcode", status="approved", kyc_status="verified"))
        db.add(MerchantCommercialAgreement(merchant_id=company.id, status="approved", version=1))
        for merchant, shortcode in ((master,"999999"), (company,"111111")):
            db.add(TenantProviderAccount(merchant_id=merchant.id, provider="mpesa", environment="sandbox",
                shortcode=shortcode, ownership_status="verified", enabled=True))
        apps = [Application(merchant_id=company.id, name=str(i), environment="test") for i in range(3)]
        db.add_all(apps); db.flush()
        for i, (app, token) in enumerate(zip(apps,tokens)):
            db.add(ApiKey(application_id=app.id, prefix=token[:16], secret_hash=sha256_text(token),
                last4=token[-4:], scopes=["payments:collections:test"] if i < 2 else ["payments:capabilities:read"]))
        profiles = [ProviderConfiguration(merchant_id=company.id, application_id=app.id,
            provider="mpesa", environment="sandbox", mode="live", enabled=True,
            service_provider_code="111111", origin="https://company.example",
            api_key_ciphertext="synthetic-key", public_key="synthetic-public",
            metadata_json={"capabilities":{"direct_debit":True}}) for app in apps[:2]]
        db.add_all(profiles); db.flush()
        company_id, app_id, profile_id = company.id, apps[0].id, profiles[0].id
        customers = [register_customer(db, merchant_id=company_id, application_id=app_id,
            key=f"customer-{i}", external_reference=f"fixture-{i}") for i in range(2)]
        customer_ids = [customer.id for customer in customers]
        db.commit()
    api = FastAPI()
    api.include_router(router, prefix="/api/v1")
    def session():
        with Session(engine) as db:
            yield db
    api.dependency_overrides[get_db] = session
    root = "/api/v1/payments/collections"
    headers = [{"Authorization":"Bearer "+t} for t in tokens]
    items = []
    with TestClient(api) as client:
        for i, customer_id in enumerate(customer_ids):
            loan = str(uuid4())
            statement = {"customer_id":customer_id,"loan_reference":loan,
                "installment_reference":str(uuid4()),"version":1,
                "as_of":today.isoformat(),"due_on":(today if i==0 else today+timedelta(days=1)).isoformat(),
                "outstanding_minor":75000,"installment_remaining_minor":50000,
                "currency":"LSL","confirm_synthetic_only":True}
            response = client.post(root+"/lender-snapshots", headers=headers[0], json=statement)
            assert response.status_code == 200, response.text
            fingerprint = response.json()["fingerprint"]
            with Session(engine) as db:
                profile = db.get(ProviderConfiguration, profile_id)
                mandate = Mandate(public_id=f"fixture-mandate-{i}", application_id=app_id,
                    merchant_id=company_id, provider="mpesa", customer_phone="26650000000",
                    third_party_reference=f"fixture-{i}", provider_mandate_id=f"synthetic-{i}",
                    status="active", frequency="monthly", first_payment_date=today.isoformat(),
                    payment_day_from=1, payment_day_to=31, expiry_date=(today+timedelta(days=31)).isoformat(),
                    metadata_json={"synthetic_loan_collection":{"synthetic_only":True,
                        "customer_id":customer_id,"loan_reference":loan,"profile_id":profile_id,
                        "profile_revision":profile.updated_at.isoformat(),"shortcode":"111111",
                        "maximum_minor":60000,"remaining_minor":40000,"partial_amount_allowed":True}})
                db.add(mandate); db.flush(); mandate_id = mandate.id; db.commit()
            items.append({"loan_reference":loan,"mandate_id":mandate_id,"expected_snapshot_version":1,
                "expected_snapshot_fingerprint":fingerprint,"requested_minor":50000})
        url = root+"/mpesa-batch-preview"
        data = {"items":items,"confirm_synthetic_only":True}
        assert client.post(url,json=data).status_code == 401
        assert client.post(url,json=data,headers=headers[2]).status_code == 403
        response = client.post(url,json=data,headers=headers[0])
        assert response.status_code == 200,response.text
        result = response.json()
        assert result["ready_count"] == 1 and result["planned_total_minor"] == 40000
        assert [r["outcome"] for r in result["items"]] == ["offline_plan_prepared","outside_due_date"]
        assert all(result[k] is False for k in ("provider_certified","mandate_verified","balance_verified",
            "retry_authorized","dispatch_enabled","posting_enabled","execution_authorized","idempotency_reserved"))
        assert response.headers["cache-control"] == "no-store"
        assert "26650000000" not in response.text and "synthetic-key" not in response.text
        assert client.post(url,json=data,headers=headers[1]).json()["planned_total_minor"] == 0
        assert client.post(url,json={**data,"items":[items[0],items[0]]},headers=headers[0]).status_code == 422
        stale = {**data,"items":[{**items[0],"expected_snapshot_version":2}]}
        assert client.post(url,json=stale,headers=headers[0]).json()["items"][0]["outcome"] == "snapshot_unavailable"
        with Session(engine) as db:
            for model in (MandateCharge, PaymentIntent, ProviderTransaction, JournalEntry):
                assert db.scalar(select(func.count()).select_from(model)) == 0
            db.add(MandateCharge(public_id="prior-fixture",mandate_id=items[0]["mandate_id"],
                application_id=app_id,merchant_id=company_id,amount=100,currency="LSL",
                status="unknown",reference="earlier-attempt"))
            db.commit()
        retry = client.post(url,json=data,headers=headers[0]).json()
        assert retry["items"][0]["outcome"] == "reconcile_original" and retry["planned_total_minor"] == 0
        with Session(engine) as db:
            mandate = db.get(Mandate, items[0]["mandate_id"]); mandate.status = "cancelled"; db.commit()
        assert client.post(url,json=data,headers=headers[0]).json()["items"][0]["outcome"] == "mandate_unavailable"
        with Session(engine) as db:
            profile = db.get(ProviderConfiguration, profile_id); profile.enabled = False; db.commit()
        assert client.post(url,json=data,headers=headers[0]).status_code == 409
