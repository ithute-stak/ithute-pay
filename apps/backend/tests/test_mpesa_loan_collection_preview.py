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
from database.models import PaymentToken, CardConsent, CardInstallment, CollectionDraft
from database.models.collection import LenderRepaymentSnapshot, LoanRepaymentHold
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
        schedule_url = root+"/mpesa-collection-schedule"
        assert client.get(schedule_url).status_code == 401
        assert client.get(schedule_url,headers=headers[2]).status_code == 403
        schedule = client.get(schedule_url,headers=headers[0])
        assert schedule.status_code == 200,schedule.text
        report = schedule.json()
        assert schedule.headers["cache-control"] == "no-store"
        assert report["due_today_count"] == 1 and report["future_count"] == 1
        assert [r["outcome"] for r in report["items"]] == ["due_today","future_revalidation_required"]
        assert [r["estimated_minor"] for r in report["items"]] == [40000,40000]
        assert report["items"][1]["scheduled_on"] == (today+timedelta(days=1)).isoformat()
        assert all(report[k] is False for k in ("scheduled_job_created","provider_certified",
            "mandate_verified","balance_verified","retry_authorized","idempotency_reserved",
            "dispatch_enabled","posting_enabled","execution_authorized"))
        assert "26650000000" not in schedule.text and "synthetic-key" not in schedule.text
        assert client.get(schedule_url,headers=headers[1]).json()["items"] == []
        assert client.get(schedule_url+"?horizon_days=0",headers=headers[0]).json()["future_count"] == 0
        assert client.get(schedule_url+"?limit=51",headers=headers[0]).status_code == 422
        first = client.get(schedule_url+"?limit=1",headers=headers[0]).json()
        second = client.get(schedule_url+"?limit=1&after="+first["next_cursor"],headers=headers[0]).json()
        assert len(first["items"]) == len(second["items"]) == 1
        assert first["items"][0]["mandate_id"] != second["items"][0]["mandate_id"]
        assert second["next_cursor"] is None
        with Session(engine) as db:
            original = db.get(Mandate, items[0]["mandate_id"])
            duplicate = Mandate(public_id="duplicate-fixture", application_id=app_id, merchant_id=company_id,
                provider="mpesa", customer_phone=original.customer_phone,
                third_party_reference="duplicate", provider_mandate_id="synthetic-duplicate",
                status="active", frequency=original.frequency, first_payment_date=original.first_payment_date,
                payment_day_from=1, payment_day_to=31, expiry_date=original.expiry_date,
                metadata_json=original.metadata_json)
            db.add(duplicate); db.flush(); duplicate_id = duplicate.id; db.commit()
        conflicts = client.get(schedule_url,headers=headers[0]).json()
        assert conflicts["manual_reconciliation_count"] == 2
        assert conflicts["due_today_count"] == 0
        assert client.post(url,json=data,headers=headers[0]).json()["items"][0]["outcome"] == "duplicate_mandate_binding"
        with Session(engine) as db:
            db.delete(db.get(Mandate,duplicate_id)); db.commit()
        with Session(engine) as db:
            for model in (MandateCharge, PaymentIntent, ProviderTransaction, JournalEntry):
                assert db.scalar(select(func.count()).select_from(model)) == 0
            db.add(MandateCharge(public_id="prior-fixture",mandate_id=items[0]["mandate_id"],
                application_id=app_id,merchant_id=company_id,amount=100,currency="LSL",
                status="unknown",reference="earlier-attempt"))
            db.commit()
        monitor = client.get(schedule_url,headers=headers[0]).json()
        assert monitor["manual_reconciliation_count"] == 1
        assert monitor["due_today_count"] == 0
        assert any(r["outcome"] == "reconcile_original" and r["estimated_minor"] == 0
                   for r in monitor["items"])
        retry = client.post(url,json=data,headers=headers[0]).json()
        assert retry["items"][0]["outcome"] == "reconcile_original" and retry["planned_total_minor"] == 0
        # A real synthetic card hold for the other loan blocks both rails.
        with Session(engine) as db:
            snapshot = db.scalar(select(LenderRepaymentSnapshot).where(
                LenderRepaymentSnapshot.loan_reference == items[1]["loan_reference"]))
            token = PaymentToken(application_id=app_id, customer_id=customer_ids[1],
                public_token="tok_"+"x"*32, provider="iveri", credential_revision="a"*64,
                provider_fingerprint="b"*64, ciphertext="synthetic-card-token")
            db.add(token); db.flush()
            consent = CardConsent(token_id=token.id, reference="card-hold-fixture",
                evidence_sha256="c"*64, credential_revision="a"*64, token_version=0,
                maximum_minor=50000, starts_on=today, ends_on=today+timedelta(days=31), frequency="monthly")
            db.add(consent); db.flush()
            draft = CollectionDraft(application_id=app_id, idempotency_key="card-hold-fixture",
                reference="card-hold-fixture", fingerprint="d"*64, provider="iveri",
                payment_method="card", amount_minor=50000, currency="LSL")
            db.add(draft); db.flush()
            installment = CardInstallment(consent_id=consent.id, draft_id=draft.id,
                period=today.strftime("%Y-%m"), due_on=snapshot.due_on, amount_minor=50000,
                consent_version=0, state="reserved")
            db.add(installment); db.flush()
            db.add(LoanRepaymentHold(application_id=app_id, installment_id=installment.id,
                draft_id=draft.id, loan_reference=snapshot.loan_reference,
                installment_reference=snapshot.installment_reference, snapshot_version=snapshot.version,
                snapshot_fingerprint=snapshot.fingerprint, amount_minor=50000))
            db.commit()
        monitor = client.get(schedule_url,headers=headers[0]).json()
        assert monitor["future_count"] == 0 and monitor["manual_reconciliation_count"] == 2
        assert client.post(url,json=data,headers=headers[0]).json()["items"][1]["outcome"] == "existing_card_hold_review"
        with Session(engine) as db:
            mandate = db.get(Mandate, items[0]["mandate_id"]); mandate.status = "cancelled"; db.commit()
        assert client.post(url,json=data,headers=headers[0]).json()["items"][0]["outcome"] == "mandate_unavailable"
        # Register a genuinely local authorization fixture through the scoped API.
        with Session(engine) as db:
            customer = register_customer(db, merchant_id=company_id, application_id=app_id,
                key="customer-local-fixture", external_reference="local-fixture")
            customer_id = customer.id
            db.commit()
        loan = str(uuid4())
        statement = {"customer_id": customer_id, "loan_reference": loan,
            "installment_reference": str(uuid4()), "version": 1,
            "as_of": today.isoformat(), "due_on": today.isoformat(),
            "outstanding_minor": 75000, "installment_remaining_minor": 50000,
            "currency": "LSL", "confirm_synthetic_only": True}
        created = client.post(root+"/lender-snapshots", headers=headers[0], json=statement)
        assert created.status_code == 200, created.text
        fixture_url = root+"/mpesa-mandate-fixtures"
        terms = {"loan_reference": loan, "expected_snapshot_version": 1,
            "expected_snapshot_fingerprint": created.json()["fingerprint"],
            "maximum_minor": 50000, "total_limit_minor": 75000, "partial_amount_allowed": True,
            "frequency": "once", "starts_on": today.isoformat(), "expires_on": today.isoformat(),
            "confirm_synthetic_only": True}
        assert client.post(fixture_url, headers=headers[2], json=terms).status_code == 403
        assert client.post(fixture_url, headers=headers[1], json=terms).status_code == 409
        assert client.post(fixture_url, headers=headers[0], json={**terms, "maximum_minor": 80000}).status_code == 422
        registered = client.post(fixture_url, headers=headers[0], json=terms)
        assert registered.status_code == 200, registered.text
        fixture = registered.json()
        assert fixture["status"] == "offline_fixture" and fixture["execution_authorized"] is False
        assert client.post(fixture_url, headers=headers[0], json=terms).json() == fixture
        assert client.post(fixture_url, headers=headers[0], json={**terms, "maximum_minor": 40000}).status_code == 409
        assert client.get(fixture_url, headers=headers[0]).json()["items"] == [fixture]
        assert client.get(fixture_url, headers=headers[1]).json()["items"] == []
        from services.mandates import is_rehearsal_mandate, _assert_provider_mandate
        from fastapi import HTTPException
        from pydantic import ValidationError
        from database.schemas.mandates import MandateCreate
        import pytest
        with Session(engine) as db:
            row = db.get(Mandate, fixture["mandate_id"])
            assert row.provider_mandate_id is None and row.msisdn_token is None
            assert is_rehearsal_mandate(row)
            with pytest.raises(HTTPException) as error:
                _assert_provider_mandate(row)
            assert error.value.status_code == 409
        with pytest.raises(ValidationError):
            MandateCreate(customer_phone="26650000000", reference="fixture",
                          metadata={"synthetic_loan_collection": {}})
        local_batch = {"items": [{"loan_reference": loan, "mandate_id": fixture["mandate_id"],
            "expected_snapshot_version": 1, "expected_snapshot_fingerprint": created.json()["fingerprint"],
            "requested_minor": 50000}], "confirm_synthetic_only": True}
        assert client.post(url, headers=headers[0], json=local_batch).json()["planned_total_minor"] == 50000
        assert client.get(schedule_url, headers=headers[0]).json()["due_today_count"] == 1
        revoke_url = fixture_url+"/"+fixture["mandate_id"]+"/revoke"
        assert client.post(revoke_url, headers=headers[1]).status_code == 404
        revoked = client.post(revoke_url, headers=headers[0]).json()
        assert revoked["status"] == "offline_revoked"
        assert client.post(revoke_url, headers=headers[0]).json() == revoked
        assert client.post(fixture_url, headers=headers[0], json=terms).json() == revoked
        assert client.post(url, headers=headers[0], json=local_batch).json()["items"][0]["outcome"] == "mandate_unavailable"
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(MandateCharge)) == 1
            for model in (PaymentIntent, ProviderTransaction, JournalEntry):
                assert db.scalar(select(func.count()).select_from(model)) == 0
        with Session(engine) as db:
            profile = db.get(ProviderConfiguration, profile_id); profile.enabled = False; db.commit()
        assert client.post(url,json=data,headers=headers[0]).status_code == 409
        assert client.get(schedule_url,headers=headers[0]).status_code == 409


def test_human_collection_monitor_role_scope_and_no_store(client, admin_token):
    from core.security import hash_password
    from database.models import TenantUserMembership, User
    from database.session import SessionLocal

    today = datetime.now(ZoneInfo("Africa/Maseru")).date()
    with SessionLocal() as db:
        master = Merchant(name="Master", slug="human-monitor-master")
        company = Merchant(name="Company", slug="human-monitor-company")
        other = Merchant(name="Other", slug="human-monitor-other")
        db.add_all([master, company, other]); db.flush()
        db.add(PlatformMerchantSettings(merchant_id=master.id, active=True))
        db.add(TenantMerchantContract(master_merchant_id=master.id, tenant_merchant_id=company.id,
            custody_mode="own_shortcode", status="approved", kyc_status="verified"))
        db.add(MerchantCommercialAgreement(merchant_id=company.id, status="approved", version=1))
        for merchant, shortcode in ((master, "999999"), (company, "111111")):
            db.add(TenantProviderAccount(merchant_id=merchant.id, provider="mpesa", environment="sandbox",
                shortcode=shortcode, ownership_status="verified", enabled=True))
        app = Application(merchant_id=company.id, name="Sandbox", environment="test")
        live = Application(merchant_id=company.id, name="Live", environment="live")
        foreign = Application(merchant_id=other.id, name="Other", environment="test")
        db.add_all([app,live,foreign]); db.flush()
        profile = ProviderConfiguration(merchant_id=company.id, application_id=app.id,
            provider="mpesa", environment="sandbox", mode="live", enabled=True,
            service_provider_code="111111", origin="https://company.example",
            api_key_ciphertext="synthetic-private-key", public_key="synthetic-public",
            metadata_json={"capabilities":{"direct_debit":True}})
        db.add(profile)
        key = ApiKey(application_id=app.id, prefix="ipb_test_fixture", secret_hash=sha256_text("fixture"),
            last4="ture", scopes=["payments:collections:test"])
        db.add(key); db.flush()
        customer = register_customer(db, merchant_id=company.id, application_id=app.id,
            key="human-customer", external_reference="human-fixture")
        loan, installment = str(uuid4()), str(uuid4())
        db.add(LenderRepaymentSnapshot(application_id=app.id, customer_id=customer.id,
            submitted_by_key_id=key.id, loan_reference=loan, installment_reference=installment,
            version=1, as_of=today, due_on=today, outstanding_minor=50000,
            installment_remaining_minor=50000, currency="LSL", fingerprint="a"*64))
        loan2 = str(uuid4())
        db.add(LenderRepaymentSnapshot(application_id=app.id, customer_id=customer.id,
            submitted_by_key_id=key.id, loan_reference=loan2, installment_reference=str(uuid4()),
            version=1, as_of=today, due_on=today, outstanding_minor=50000,
            installment_remaining_minor=50000, currency="LSL", fingerprint="b"*64))
        # Reload the persisted revision so SQLite and PostgreSQL serialize identically.
        db.refresh(profile)
        db.add(Mandate(public_id="human-monitor-fixture", application_id=app.id,
            merchant_id=company.id, provider="mpesa", customer_phone="26650000000",
            third_party_reference="human-fixture", provider_mandate_id="synthetic-private-id",
            status="active", frequency="monthly", first_payment_date=today.isoformat(),
            payment_day_from=1, payment_day_to=31, expiry_date=(today+timedelta(days=31)).isoformat(),
            metadata_json={"synthetic_loan_collection":{"synthetic_only":True,
                "customer_id":customer.id,"loan_reference":loan,"profile_id":profile.id,
                "profile_revision":profile.updated_at.isoformat(),"shortcode":"111111",
                "maximum_minor":50000,"remaining_minor":50000,"partial_amount_allowed":True}}))
        for role in ("finance", "viewer", "outsider", "owner", "manager"):
            user = User(email=f"{role}-monitor@example.com", full_name=role,
                role="tenant_user", password_hash=hash_password("Password123!"))
            db.add(user); db.flush()
            if role != "outsider":
                db.add(TenantUserMembership(user_id=user.id, merchant_id=company.id, role=role))
        company_id, app_id, live_id, foreign_id = company.id, app.id, live.id, foreign.id
        profile_id = profile.id
        db.commit()

    def login(role):
        client.cookies.clear()
        response = client.post("/api/v1/auth/login",
            json={"email":f"{role}-monitor@example.com","password":"Password123!"})
        assert response.status_code == 200, response.text
        token = response.json()["access_token"]
        client.cookies.clear()
        return {"Authorization":"Bearer "+token}

    finance, viewer, outsider = login("finance"), login("viewer"), login("outsider")
    owner, manager = login("owner"), login("manager")
    admin = {"Authorization":"Bearer "+admin_token}
    tenant_url = f"/api/v1/tenant-portal/merchants/{company_id}/applications/{app_id}/mpesa/collection-schedule"
    admin_url = f"/api/v1/admin/merchant-network/tenants/{company_id}/mpesa-profiles/{app_id}/collection-schedule"
    assert client.get(tenant_url).status_code == 401
    assert client.get(tenant_url,headers=viewer).status_code == 403
    assert client.get(tenant_url,headers=outsider).status_code == 404
    assert client.get(admin_url,headers=finance).status_code == 403
    response = client.get(tenant_url,headers=finance)
    assert response.status_code == 200,response.text
    assert response.headers["cache-control"] == "no-store"
    report = response.json()
    assert report["due_today_count"] == 1 and report["items"][0]["loan_reference"] == loan
    assert report["items"][0]["estimated_minor"] == 50000
    assert report["execution_authorized"] is False and report["retry_authorized"] is False
    assert "snapshot_fingerprint" not in response.text
    assert "26650000000" not in response.text and "synthetic-private" not in response.text
    assert client.get(admin_url,headers=admin).json() == report
    for url, headers in ((tenant_url, finance),(admin_url,admin)):
        assert client.get(url.replace(app_id,live_id),headers=headers).status_code == 404
        assert client.get(url.replace(app_id,foreign_id),headers=headers).status_code == 404
        assert client.get(url+"?limit=51",headers=headers).status_code == 422
        assert client.post(url,headers=headers).status_code == 405
    readiness_url = tenant_url.replace("collection-schedule", "authorization-readiness")
    admin_readiness = admin_url.replace("collection-schedule", "authorization-readiness")
    assert client.get(readiness_url).status_code == 401
    assert client.get(readiness_url, headers=viewer).status_code == 403
    assert client.get(readiness_url, headers=outsider).status_code == 404
    assert client.get(admin_readiness, headers=finance).status_code == 403
    for url, headers in ((readiness_url, finance), (admin_readiness, admin)):
        assert client.get(url.replace(app_id, foreign_id), headers=headers).status_code == 404
        assert client.post(url, headers=headers).status_code == 405
        result = client.get(url, headers=headers)
        assert result.status_code == 200, result.text
        assert result.headers["cache-control"] == "no-store"
        report = result.json()
        assert report["environment"] == "sandbox"
        assert report["credentials"] == {"api_key_present": True, "public_key_present": True, "origin_present": True}
        assert report["local_rehearsal_ready"] is True
        assert all(report["checks"].values())
        assert report["provider_authorized"] is False
        assert report["credential_connectivity_verified"] is False
        assert report["customer_consent_verified"] is False
        assert report["dispatch_enabled"] is False and report["execution_authorized"] is False
        assert len(report["activation_requirements"]) == 5
        products = {c["product"]: c for c in report["capabilities"]}
        assert products["direct_debit"]["locally_configured"] is True
        assert not products["direct_debit"]["requested"]
        assert all(c["provider_authorized"] is False for c in products.values())
        assert "synthetic-private-key" not in result.text and "synthetic-public" not in result.text
        assert "111111" not in result.text and "https://company.example" not in result.text
        production = client.get(url.replace(app_id, live_id), headers=headers)
        assert production.status_code == 200, production.text
        missing = production.json()
        assert missing["environment"] == "production" and missing["profile_status"] == "not_configured"
        assert not any(missing["credentials"].values())
        assert missing["local_rehearsal_ready"] is False and missing["execution_authorized"] is False
    def summary_counts(url, headers, product="direct_debit", category="product_permission"):
        response = client.get(url, headers=headers)
        assert response.status_code == 200, response.text
        summary = response.json()["certification_summary"]
        assert summary["provider_authorized"] is False
        assert summary["execution_authorized"] is False and summary["dispatch_enabled"] is False
        assert len(summary["products"]) == 7
        assert all(len(p["categories"]) == 4 for p in summary["products"])
        row = next(p for p in summary["products"] if p["product"] == product)
        return next(c for c in row["categories"] if c["category"] == category)

    def expected_counts(current=0, pending=0, stale=0, adverse=0, category="product_permission"):
        return dict(category=category, current=current, pending=pending, stale=stale, adverse=adverse)

    assert summary_counts(readiness_url, finance) == expected_counts()
    assert summary_counts(admin_readiness, admin) == expected_counts()
    evidence_url = tenant_url.replace("collection-schedule", "certification-evidence")
    evidence_admin = admin_url.replace("collection-schedule", "certification-evidence")
    assert client.get(evidence_url).status_code == 401
    assert client.get(evidence_url, headers=viewer).status_code == 403
    assert client.get(evidence_url, headers=outsider).status_code == 404
    assert client.get(evidence_admin, headers=finance).status_code == 403
    report = client.get(evidence_url, headers=owner).json()
    assert report["can_submit"] is True and report["can_review"] is False
    assert report["profile_revision"] and not report["items"]
    evidence_revision = report["profile_revision"]
    assert client.get(evidence_url, headers=finance).json()["can_submit"] is False
    assert client.get(evidence_url.replace(app_id, foreign_id), headers=owner).status_code == 404
    assert client.get(evidence_url.replace(app_id, live_id), headers=owner).json()["profile_revision"] is None
    record = {"request_key": str(uuid4()), "expected_profile_revision": report["profile_revision"],
        "product": "direct_debit", "category": "product_permission", "provider_reference": "VOD-CASE-123",
        "restrictions_reference": "VOD-TERMS-123", "issued_on": today.isoformat(),
        "expires_on": (today+timedelta(days=30)).isoformat(), "confirm_reference_only": True}
    assert client.post(evidence_url, headers=finance, json=record).status_code == 403
    assert client.post(evidence_url, headers=owner, json={**record, "unexpected": "secret"}).status_code == 422
    assert client.post(evidence_url, headers=owner, json={**record, "product": "unknown"}).status_code == 422
    assert client.post(evidence_url, headers=owner, json={**record, "provider_reference": "https://example.com"}).status_code == 422
    assert client.post(evidence_url, headers=owner, json={**record, "expected_profile_revision": "0"*64}).status_code == 409
    assert client.post(evidence_url.replace(app_id, live_id), headers=owner, json=record).status_code == 409
    saved = client.post(evidence_url, headers=owner, json=record)
    assert saved.status_code == 200, saved.text
    assert saved.headers["cache-control"] == "no-store"
    item = saved.json()
    assert item["status"] == "submitted" and item["revision"] == 0
    assert item["provider_authorized"] is False and item["execution_authorized"] is False
    assert item["submitted_at"].endswith("+00:00")
    assert client.post(evidence_url, headers=owner, json=record).json() == item
    assert client.post(evidence_url, headers=owner, json={**record, "provider_reference": "OTHER-CASE"}).status_code == 409
    assert client.post(evidence_url, headers=owner, json={**record, "request_key": str(uuid4())}).status_code == 409
    review = {"decision": "accepted_for_local_review", "reason": "reference_checked",
        "expected_revision": 0, "confirm_local_review_only": True}
    review_url = evidence_admin+"/"+item["id"]+"/review"
    assert client.post(review_url, headers=owner, json=review).status_code == 403
    assert client.post(review_url.replace(app_id, live_id), headers=admin, json=review).status_code == 404
    # The service itself rejects same-actor review independently of route roles.
    from services.mpesa_certification import EvidenceDecision, review_evidence
    from database.models import MpesaCertificationEvidence
    import pytest
    with SessionLocal() as db:
        evidence = db.get(MpesaCertificationEvidence, item["id"])
        with pytest.raises(ValueError, match="Independent reviewer"):
            review_evidence(db, app=db.get(Application, app_id), environment="sandbox",
                actor_id=evidence.submitted_by, evidence_id=item["id"], data=EvidenceDecision.model_validate(review))
    reviewed = client.post(review_url, headers=admin, json=review)
    assert reviewed.status_code == 200, reviewed.text
    accepted = reviewed.json()
    assert accepted["current_local_review"] is True and accepted["provider_authorized"] is False
    assert accepted["revision"] == 1 and len(accepted["history"]) == 1
    assert accepted["history"][0]["reviewed_at"].endswith("+00:00")
    assert summary_counts(readiness_url, finance) == expected_counts(current=1)
    assert summary_counts(admin_readiness, admin) == expected_counts(current=1)
    assert summary_counts(readiness_url.replace(app_id, live_id), finance) == expected_counts()
    assert "VOD-CASE-123" not in client.get(readiness_url, headers=finance).text
    assert accepted["history"][0]["reviewed_by"] != accepted["submitted_by"]
    assert client.post(review_url, headers=admin, json=review).status_code == 409
    tenant_report = client.get(evidence_url, headers=finance)
    assert tenant_report.json()["items"][0]["current_local_review"] is True
    assert "reviewed_by" not in tenant_report.text and "profile_binding" not in tenant_report.text
    assert "synthetic-private-key" not in tenant_report.text
    # A second future-expiring and a historical expired reference exercise pagination and stale reviews.
    second = client.post(evidence_url, headers=manager, json={**record,
        "request_key": str(uuid4()), "provider_reference": "VOD-CASE-456"}).json()
    assert second["status"] == "submitted"
    expired = client.post(evidence_url, headers=owner, json={**record,
        "request_key": str(uuid4()), "provider_reference": "VOD-CASE-EXPIRED",
        "issued_on": (today-timedelta(days=2)).isoformat(), "expires_on": (today-timedelta(days=1)).isoformat()}).json()
    assert expired["expired"] is True
    assert summary_counts(readiness_url, finance) == expected_counts(current=1, pending=1, stale=1)
    assert client.post(evidence_admin+"/"+expired["id"]+"/review", headers=admin, json=review).status_code == 409
    first = client.get(evidence_url+"?limit=1", headers=finance).json()
    assert len(first["items"]) == 1 and first["next_cursor"]
    next_page = client.get(evidence_url+"?limit=1&after="+first["next_cursor"], headers=finance).json()
    assert next_page["items"][0]["id"] != first["items"][0]["id"]
    assert client.get(evidence_url+"?limit=51", headers=finance).status_code == 422
    revoked_review = client.post(review_url, headers=admin, json={**review, "expected_revision": 1,
        "decision": "revoked", "reason": "provider_withdrawn"})
    assert revoked_review.status_code == 200, revoked_review.text
    assert revoked_review.json()["status"] == "revoked" and not revoked_review.json()["current_local_review"]
    assert len(revoked_review.json()["history"]) == 2
    assert summary_counts(readiness_url, finance) == expected_counts(pending=1, stale=1, adverse=1)
    # The checklist aggregates the entire scope, not just the first evidence page.
    with SessionLocal() as db:
        original = db.get(MpesaCertificationEvidence, item["id"])
        for n in range(51):
            db.add(MpesaCertificationEvidence(merchant_id=original.merchant_id,
                application_id=app_id, environment="sandbox", profile_binding=original.profile_binding,
                request_key=str(uuid4()), product="collection", category="credentials",
                provider_reference=f"VOD-CHECKLIST-{n}", submitted_by=original.submitted_by,
                issued_on=today))
        db.commit()
    assert summary_counts(readiness_url, finance, "collection", "credentials") == expected_counts(
        pending=51, category="credentials")
    assert client.post(review_url, headers=admin, json=review).status_code == 409
    fixtures = tenant_url.replace("collection-schedule", "mandate-fixtures")
    assert client.get(fixtures).status_code == 401
    assert client.get(fixtures, headers=viewer).status_code == 403
    assert client.get(fixtures, headers=outsider).status_code == 404
    for invalid in (live_id, foreign_id):
        assert client.get(fixtures.replace(app_id, invalid), headers=owner).status_code == 404
    report = client.get(fixtures, headers=finance)
    assert report.status_code == 200, report.text
    assert report.headers["cache-control"] == "no-store"
    assert report.json()["can_manage"] is False
    assert report.json()["items"] == []
    assert client.get(fixtures, headers=owner).json()["can_manage"] is True
    assert client.get(fixtures, headers=manager).json()["can_manage"] is True
    snapshot_url = fixtures+"/snapshot/"+loan2
    assert client.get(snapshot_url, headers=finance).status_code == 403
    snapshot = client.get(snapshot_url, headers=owner)
    assert snapshot.status_code == 200, snapshot.text
    assert snapshot.headers["cache-control"] == "no-store"
    assert snapshot.json()["version"] == 1
    assert snapshot.json()["debt_verified"] is False
    assert "fingerprint" not in snapshot.json() and "customer_id" not in snapshot.json()
    terms = {"loan_reference":loan2, "expected_snapshot_version":1,
        "maximum_minor":50000, "total_limit_minor":50000, "partial_amount_allowed":True,
        "frequency":"once", "starts_on":today.isoformat(), "expires_on":today.isoformat(),
        "confirm_synthetic_only":True}
    assert client.post(fixtures, headers=finance, json=terms).status_code == 403
    assert client.post(fixtures, headers=owner, json={**terms,"expected_snapshot_version":2}).status_code == 409
    assert client.post(fixtures, headers=owner, json={**terms,"confirm_synthetic_only":False}).status_code == 422
    assert client.post(fixtures, headers=owner, json={**terms,"customer_phone":"26650000000"}).status_code == 422
    registered = client.post(fixtures, headers=manager, json=terms)
    assert registered.status_code == 200, registered.text
    fixture = registered.json()
    assert fixture["status"] == "offline_fixture"
    assert fixture["dispatch_enabled"] is False and fixture["execution_authorized"] is False
    assert registered.headers["cache-control"] == "no-store"
    assert client.post(fixtures, headers=owner, json=terms).json() == fixture
    assert client.get(fixtures, headers=finance).json()["items"] == [fixture]
    revoke = fixtures+"/"+fixture["mandate_id"]+"/revoke"
    assert client.post(revoke, headers=finance).status_code == 403
    assert client.post(fixtures+"/"+str(uuid4())+"/revoke", headers=owner).status_code == 404
    revoked = client.post(revoke, headers=owner)
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["status"] == "offline_revoked"
    assert client.post(revoke, headers=owner).json() == revoked.json()
    assert client.get(fixtures, headers=finance).json()["items"] == [revoked.json()]
    with SessionLocal() as db:
        profile = db.get(ProviderConfiguration, profile_id)
        profile.enabled = False
        profile.mode = "disabled"
        profile.metadata_json = {"requested_capabilities": ["direct_debit"], "capabilities": {"direct_debit": False}}
        db.commit()
    stale_report = client.get(evidence_url, headers=owner).json()
    assert stale_report["profile_revision"] != evidence_revision
    assert all(i["profile_changed"] and not i["current_local_review"] for i in stale_report["items"])
    assert client.post(evidence_admin+"/"+second["id"]+"/review", headers=admin, json=review).status_code == 409
    assert client.post(evidence_url, headers=owner, json=record).status_code == 409
    draft = client.get(readiness_url, headers=owner).json()
    assert draft["local_rehearsal_ready"] is False
    assert summary_counts(readiness_url, owner) == expected_counts(stale=3)
    assert summary_counts(readiness_url, owner, "collection", "credentials") == expected_counts(
        stale=51, category="credentials")
    assert draft["checks"]["credential_fields_present"] is True
    assert draft["checks"]["profile_configuration_checks_passed"] is False
    direct_debit = next(c for c in draft["capabilities"] if c["product"] == "direct_debit")
    assert direct_debit == {"product": "direct_debit", "requested": True, "locally_configured": False, "provider_authorized": False}
    with SessionLocal() as db:
        for model in (MandateCharge, PaymentIntent, ProviderTransaction, JournalEntry):
            assert db.scalar(select(func.count()).select_from(model)) == 0
