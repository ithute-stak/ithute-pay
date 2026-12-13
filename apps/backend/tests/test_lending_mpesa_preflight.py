"""Two reviewed lending companies can rehearse payments but never dispatch them."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from core.developer_scopes import LENDING_MPESA_SCOPE, LENDING_MPESA_REQUEST_SCOPE
from core.security import generate_secret, hash_password, sha256_text
from database.models import (
    ApiKey, Application, CheckoutSession, CollectionDraft, JournalEntry, LendingCompanyBinding,
    Merchant, MerchantCommercialAgreement, MpesaDirectDisbursementPlan, PaymentCustomer,
    PaymentIntent, PaymentLink, Payout, PlatformMerchantSettings, ProviderConfiguration,
    ProviderTransaction, TenantMerchantContract, TenantProviderAccount, User,
)
from database.session import SessionLocal
from services.mpesa_direct_disbursement import create as create_admin_plan

ROOT = "/api/v1/payments/lending/mpesa"
SNAPSHOTS = "/api/v1/payments/collections/lender-snapshots"


def _key(db, app, scope, prefix="ipb_test_"):
    secret = generate_secret(prefix, 32)
    db.add(ApiKey(application_id=app.id, name="Synthetic key", prefix=secret[:16],
                  secret_hash=sha256_text(secret), last4=secret[-4:], scopes=[scope],
                  expires_at=datetime.now(timezone.utc)+timedelta(days=7)))
    return {"Authorization": "Bearer " + secret}


def setup():
    companies = []
    with SessionLocal() as db:
        master = Merchant(name="Master", slug="preflight-master")
        administrator = User(email="plan-admin@example.com", full_name="Plan Administrator",
                             role="platform_admin", password_hash=hash_password("Password123!"))
        db.add_all([master, administrator]); db.flush()
        db.add(PlatformMerchantSettings(merchant_id=master.id, active=True))
        db.add(TenantProviderAccount(merchant_id=master.id, provider="mpesa", environment="sandbox",
                                     shortcode="999999", ownership_status="verified", enabled=True))
        for index in range(2):
            company = Merchant(name=f"Company {index}", slug=f"preflight-{index}")
            db.add(company); db.flush()
            contract = TenantMerchantContract(master_merchant_id=master.id, tenant_merchant_id=company.id,
                custody_mode="own_shortcode", status="approved", kyc_status="verified")
            app = Application(merchant_id=company.id, environment="test", name="Reviewed app", status="active")
            sibling = Application(merchant_id=company.id, environment="test", name="Unbound app", status="active")
            live = Application(merchant_id=company.id, environment="live", name="Live", status="active")
            db.add_all([contract, app, sibling, live]); db.flush()
            external = str(uuid4())
            db.add(LendingCompanyBinding(platform="loanhub", external_company_id=external,
                merchant_id=company.id, application_id=app.id, contract_id=contract.id, environment="test",
                status="active", created_by=administrator.id, activated_by=administrator.id,
                activated_at=datetime.now(timezone.utc)))
            shortcode = str(111111+index)
            db.add(TenantProviderAccount(merchant_id=company.id, provider="mpesa", environment="sandbox",
                                         shortcode=shortcode, ownership_status="verified", enabled=True))
            db.add(MerchantCommercialAgreement(merchant_id=company.id, status="approved", version=1,
                effective_at=datetime(2020, 1, 1, tzinfo=timezone.utc),
                inbound_percentage_fee=Decimal("1"), outbound_percentage_fee=Decimal("2")))
            profile = ProviderConfiguration(merchant_id=company.id, application_id=app.id,
                provider="mpesa", environment="sandbox", mode="live", enabled=True,
                service_provider_code=shortcode, origin="https://company.example",
                api_key_ciphertext="synthetic-key", public_key="synthetic-public",
                metadata_json={"capabilities":{"collection":True,"payout":True}})
            customer = PaymentCustomer(application_id=app.id, external_reference="borrower-fixture",
                                       idempotency_key="customer-fixture")
            db.add_all([profile, customer]); db.flush()
            companies.append(dict(merchant=company.id, app=app.id, sibling=sibling.id, live=live.id,
                external=external, profile=profile.id, customer=customer.id, admin=administrator.id,
                loan=str(uuid4()), headers=_key(db, app, LENDING_MPESA_SCOPE),
                collection=_key(db, app, "payments:collections:test"),
                requests=_key(db, app, LENDING_MPESA_REQUEST_SCOPE),
                unbound_requests=_key(db, sibling, LENDING_MPESA_REQUEST_SCOPE),
                live_requests=_key(db, live, LENDING_MPESA_REQUEST_SCOPE, "ipb_live_"),
                unbound=_key(db, sibling, LENDING_MPESA_SCOPE),
                live_token=_key(db, live, LENDING_MPESA_SCOPE, "ipb_live_")))
        db.commit()
    return companies


def _snapshot(client, company):
    today = datetime.now(ZoneInfo("Africa/Maseru")).date().isoformat()
    response = client.post(SNAPSHOTS, headers=company["collection"], json={
        "customer_id":company["customer"],"loan_reference":company["loan"],
        "installment_reference":str(uuid4()),"version":1,"as_of":today,"due_on":today,
        "outstanding_minor":75000,"installment_remaining_minor":50000,"confirm_synthetic_only":True})
    assert response.status_code == 200, response.text
    return response.json()


def terms(company, **extra):
    return {"customer_id":company["customer"],"loan_reference":company["loan"],
            "reference":"loan-operation-001","amount_minor":50000,
            "currency":"LSL","confirm_synthetic_only":True,**extra}


def call(client, path, company, data):
    return client.post(ROOT+path, headers=company["headers"], json=data)


def test_scoped_preflights_and_local_plan_recovery(client):
    alpha, beta = setup()
    snap = _snapshot(client, alpha)
    _snapshot(client, beta)
    payout = terms(alpha, purpose="new_loan")
    checkout = terms(alpha, purpose="installment", expected_snapshot_version=snap["version"],
                     expected_snapshot_fingerprint=snap["fingerprint"])
    for path, data in (("/disbursement-preview",payout),("/checkout-preview",checkout)):
        assert client.post(ROOT+path,json=data).status_code == 401
        for headers in (alpha["collection"], alpha["unbound"], alpha["live_token"]):
            assert client.post(ROOT+path,headers=headers,json=data).status_code == 403
        assert call(client,path,beta,data).status_code == 409
        assert call(client,path,alpha,{**data,"merchant_id":beta["merchant"]}).status_code == 422
        assert call(client,path,alpha,{**data,"confirm_synthetic_only":False}).status_code == 422
    resp = call(client,"/disbursement-preview",alpha,payout)
    assert resp.status_code == 200, resp.text
    assert resp.headers["Cache-Control"] == "no-store"
    result = resp.json()
    assert result["external_company_id"] == alpha["external"]
    assert result["planned_borrower_minor"] == 50000 and result["estimated_commission_minor"] == 1000, result
    assert call(client,"/disbursement-preview",alpha,{**payout,"purpose":"top_up_cash","amount_minor":10000}).json()["planned_borrower_minor"] == 10000
    resp = call(client,"/checkout-preview",alpha,checkout)
    assert resp.status_code == 200,resp.text
    result = resp.json()
    assert result["planned_collection_minor"] == 50000 and result["estimated_commission_minor"] == 500, result
    assert result["checkout_issued"] is False
    for flag in ("dispatch_enabled","posting_enabled","execution_authorized","live_enabled","financial_evidence","money_moved","idempotency_reserved"):
        assert result[flag] is False
    assert "synthetic-key" not in resp.text and "999999" not in resp.text and "111111" not in resp.text
    partial = {**checkout,"purpose":"partial_repayment","amount_minor":20000}
    assert call(client,"/checkout-preview",alpha,partial).json()["planned_collection_minor"] == 20000
    assert call(client,"/checkout-preview",alpha,{**partial,"amount_minor":50000}).json()["planned_collection_minor"] == 0
    settlement = {**checkout,"purpose":"early_settlement","amount_minor":70000,
                  "settlement_quote_reference":str(uuid4()),"settlement_quote_amount_minor":70000}
    assert call(client,"/checkout-preview",alpha,settlement).json()["planned_collection_minor"] == 70000
    assert call(client,"/checkout-preview",alpha,{**settlement,"settlement_quote_amount_minor":69000}).status_code == 422
    assert call(client,"/checkout-preview",alpha,{**settlement,"amount_minor":80000,"settlement_quote_amount_minor":80000}).json()["planned_collection_minor"] == 0
    assert call(client,"/checkout-preview",alpha,{**checkout,"expected_snapshot_version":2}).status_code == 409
    assert client.post("/api/v1/payouts",headers=alpha["headers"],json={}).status_code == 403
    assert client.post("/api/v1/checkout-sessions",headers=alpha["headers"],json={}).status_code == 403
    with SessionLocal() as db:
        for model in (Payout, CheckoutSession, PaymentIntent, PaymentLink, JournalEntry,
                      ProviderTransaction, CollectionDraft, MpesaDirectDisbursementPlan):
            assert db.scalar(select(func.count()).select_from(model)) == 0
        # A real local plan is created only by the existing administrator flow.
        plan = create_admin_plan(db,company_id=alpha["merchant"],application_id=alpha["app"],
            actor_id=alpha["admin"],amount_minor=50000,source_reference="loan-operation-001",
            beneficiary_reference=alpha["customer"],idempotency_key="admin-plan-001")
        plan_id = plan.id
        db.commit()
    recovered = client.get(ROOT+"/disbursement-plans",params={"reference":"loan-operation-001"},headers=alpha["headers"])
    assert recovered.status_code == 200,recovered.text
    assert recovered.json()["id"] == plan_id and recovered.json()["status"] == "pending_review"
    assert recovered.json()["retry_authorized"] is False
    assert client.get(ROOT+"/disbursement-plans/"+plan_id,headers=beta["headers"]).status_code == 404
    assert client.get(ROOT+"/disbursement-plans",params={"reference":"loan-operation-001"},headers=beta["headers"]).status_code == 404
    assert call(client,"/disbursement-preview",alpha,payout).json()["planned_borrower_minor"] == 0
    assert call(client,"/disbursement-preview",beta,terms(beta,purpose="new_loan")).json()["planned_borrower_minor"] == 50000


def test_duplicate_references_and_profile_fallback_block_checkout(client):
    alpha, beta = setup()
    snap = _snapshot(client, alpha)
    checkout = terms(alpha,purpose="installment",expected_snapshot_version=1,
                      expected_snapshot_fingerprint=snap["fingerprint"])
    # An unresolved record on another app of the same company blocks the
    # reference regardless of provider; another company's record does not.
    with SessionLocal() as db:
        foreign = PaymentIntent(public_id="foreign-ref",merchant_id=beta["merchant"],application_id=beta["app"],
            amount=Decimal("500"),reference="LOAN-OPERATION-001",provider="iveri",status="unknown")
        db.add(foreign); db.commit()
    assert call(client,"/checkout-preview",alpha,checkout).json()["planned_collection_minor"] == 50000
    with SessionLocal() as db:
        local = PaymentIntent(public_id="local-ref",merchant_id=alpha["merchant"],application_id=alpha["sibling"],
            amount=Decimal("500"),reference="Loan-Operation-001",provider="iveri",status="unknown")
        db.add(local); db.commit()
    result = call(client,"/checkout-preview",alpha,checkout).json()
    assert result["planned_collection_minor"] == 0
    assert "existing_reference_requires_reconciliation" in result["blockers"]
    with SessionLocal() as db:
        db.get(ProviderConfiguration,alpha["profile"]).application_id = None
        db.commit()
    result = call(client,"/checkout-preview",alpha,{**checkout,"reference":"another-operation"}).json()
    assert result["planned_collection_minor"] == 0
    assert "exact_application_profile_required" in result["blockers"]


def test_company_playground_uses_scoped_preflights_without_persistence(client):
    from database.models import Event, LendingMpesaRequest, TenantUserMembership, WebhookDelivery
    from fastapi.testclient import TestClient
    from main import app
    a, b = setup()
    snap = _snapshot(client, a)
    _snapshot(client, b)
    with SessionLocal() as db:
        developer = User(email="playground@example.com", full_name="Developer",
                         role="merchant_user", password_hash=hash_password("Password123!"))
        db.add(developer); db.flush()
        db.add(TenantUserMembership(user_id=developer.id, merchant_id=a["merchant"],
                                     role="developer", status="active"))
        db.commit()
    def path(company):
        return f"/api/v1/tenant-portal/merchants/{company['merchant']}/applications/{company['app']}/integration/playground"
    portal = TestClient(app)
    assert portal.post("/api/v1/auth/login",json={"email":"playground@example.com","password":"Password123!"}).status_code == 200
    def run(body):
        return portal.post(path(a), headers={"X-CSRF-Token":portal.cookies.get("ipb_csrf","")}, json=body)
    report = portal.get(path(a))
    assert report.status_code == 200 and "no-store" in report.headers["cache-control"]
    assert report.json()["customers"] == [a["customer"]]
    assert report.json()["loans"][0]["expected_snapshot_fingerprint"] == snap["fingerprint"]
    assert b["customer"] not in report.text and b["loan"] not in report.text
    assert portal.get(path(b)).status_code == 404
    assert run(terms(b,purpose="new_loan")).status_code == 409
    assert run(terms(a,purpose="new_loan",merchant_id=b["merchant"])).status_code == 422
    def counts():
        with SessionLocal() as db:
            return [db.scalar(select(func.count()).select_from(m)) for m in
                    (Event,WebhookDelivery,LendingMpesaRequest,Payout,CheckoutSession,JournalEntry,ProviderTransaction)]
    before = counts()
    for purpose in ("new_loan","top_up_cash","installment","partial_repayment","early_settlement"):
        body = terms(a,purpose=purpose)
        if purpose not in ("new_loan","top_up_cash"):
            body.update(expected_snapshot_version=1,expected_snapshot_fingerprint=snap["fingerprint"])
        if purpose == "partial_repayment":
            assert "partial_amount_must_be_below_installment" in run(body).json()["blockers"]
            body["amount_minor"] = 10000
        if purpose == "early_settlement":
            body.update(settlement_quote_reference=str(uuid4()),settlement_quote_amount_minor=50000)
        result = run(body)
        assert result.status_code == 200,result.text
        assert result.json()["configuration_and_reference_checks_passed"]
        assert not any(result.json()[k] for k in ("persisted","money_moved","execution_authorized"))
    assert run({**body,"expected_snapshot_version":2}).status_code == 409
    assert counts() == before
    with SessionLocal() as db:
        db.get(Application,a["app"]).status = "inactive"
        db.commit()
    assert portal.get(path(a)).status_code == run(body).status_code == 403
