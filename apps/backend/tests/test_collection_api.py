from datetime import datetime, timezone, timedelta
from fastapi import FastAPI, Depends
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from database.base import Base
from database.config.config import settings
from database.models import Merchant, Application, ApiKey, CollectionDraft, PaymentIntent, JournalEntry
from database.models.tenancy import TenantMerchantContract
from database.session import get_db
from core.access_control import merchant_context
from services.security_service import sha256_text
from routers.collections import router
from database.models import ProviderConfiguration
from services.payment_customers import register_customer
from services.payment_tokens import register_fixture
from providers.iveri.cards import CardToken
from providers.iveri.config import IVeriTestConfig
from providers.iveri.authentication import DigestCredentials
from providers.iveri.credential_binding import seal_credentials

SCOPE="payments:collections:test"


def test_collection_api_real_authentication(monkeypatch):
    monkeypatch.setattr(settings,"API_SIGNATURE_REQUIRED_BY_DEFAULT",False)
    monkeypatch.setattr(settings,"DATA_ENCRYPTION_KEY","synthetic-test-encryption-key-only-12345")
    engine=create_engine("sqlite://",poolclass=StaticPool,connect_args={"check_same_thread":False})
    Base.metadata.create_all(engine)
    tokens=["ipb_test_"+c*40 for c in ("a","b","c")]
    with Session(engine) as db:
        master=Merchant(name="Master",slug="collection-master")
        tenant=Merchant(name="Tenant",slug="collection-tenant")
        db.add_all([master,tenant]);db.flush()
        apps=[Application(merchant_id=tenant.id,name=str(i),environment="test") for i in range(3)]
        db.add_all(apps);db.flush()
        keys=[ApiKey(application_id=a.id,prefix=t[:16],secret_hash=sha256_text(t),last4=t[-4:],
            scopes=[SCOPE] if i<2 else ["payments:capabilities:read"]) for i,(a,t) in enumerate(zip(apps,tokens))]
        contract=TenantMerchantContract(master_merchant_id=master.id,tenant_merchant_id=tenant.id,
            status="approved",kyc_status="verified",custody_mode="own_shortcode")
        db.add_all([*keys,contract]);db.flush()
        scope=dict(merchant_id=tenant.id,application_id=apps[0].id)
        customer=register_customer(db,**scope,key="customer-key",external_reference="customer-fixture")
        creds=DigestCredentials(IVeriTestConfig("11111111-1111-4111-8111-111111111111",
            "22222222-2222-4222-8222-222222222222"),"synthetic-secret")
        db.add(ProviderConfiguration(**scope,provider="iveri",environment="sandbox",mode="disabled",
            enabled=False,api_key_ciphertext=seal_credentials(creds,**scope)))
        db.flush()
        fixture=register_fixture(db,**scope,customer_id=customer.id,
            token=CardToken("33333333-3333-4333-8333-333333333333","1234........5678","1229"))
        customer_id,public_token=customer.id,fixture.public_token
        db.commit()
        kid,cid,aid=keys[0].id,contract.id,apps[0].id
    api=FastAPI()
    api.include_router(router,prefix="/api/v1")
    @api.post("/api/v1/payment-intents")
    def execution(ctx=Depends(merchant_context)):
        raise AssertionError("Rehearsal credential reached execution")
    def session():
        with Session(engine) as db:
            yield db
    api.dependency_overrides[get_db]=session
    url="/api/v1/payments/collections"
    headers=[{"Authorization":"Bearer "+t,"Idempotency-Key":"key-001"} for t in tokens]
    data={"amount":"2000.00","reference":"repayment-001",
          "instrument":{"type":"card","customer_id":customer_id,"payment_token":public_token}}
    with TestClient(api) as client:
        route_url=url+"/payfac-recurring-route-preview"
        assert client.get(route_url).status_code==401
        assert client.get(route_url,headers=headers[2]).status_code==403
        assert client.get(route_url,headers=headers[0]).status_code==409
        # Stage synthetic reviewed routes; actual review lifecycle is covered by
        # test_iveri_payfac_network. No master identity is supplied by the caller.
        from uuid import uuid4
        from database.models import PlatformMerchantSettings
        from database.models.iveri_payfac import IVeriPayfacProfile, IVeriPayfacRecurringMapping
        from providers.iveri.environment_profiles import ProfileInput, save_profile
        with Session(engine) as db:
            master_id=db.get(TenantMerchantContract,cid).master_merchant_id
            db.add(PlatformMerchantSettings(merchant_id=master_id,active=True))
            initial=Application(merchant_id=master_id,name="Initial",environment="test")
            recurring=Application(merchant_id=master_id,name="Recurring",environment="test")
            db.add_all([initial,recurring]); db.flush()
            for app,product in ((initial,"collections"),(recurring,"recurring")):
                save_profile(db,merchant_id=master_id,application_id=app.id,environment="sandbox",
                    data=ProfileInput(expected_version=0,certificate_id=uuid4(),
                        provider_application_id=uuid4(),authentication="legacy",products=[product]))
            proposer, reviewer=str(uuid4()),str(uuid4())
            db.add(IVeriPayfacProfile(application_id=aid,master_application_id=initial.id,
                master_profile_version=1,sub_id="TEST-TENANT",name="Synthetic tenant",
                city="Maseru",region="Maseru",postal_code="100",address="Synthetic",
                category_code="5311",settlement_reference=str(uuid4()),funding_reference=str(uuid4()),
                state="reviewed",proposed_by=proposer,reviewed_by=reviewer))
            db.flush()
            db.add(IVeriPayfacRecurringMapping(application_id=aid,recurring_application_id=recurring.id,
                recurring_profile_version=1,proposed_by=proposer,reviewed_by=reviewer))
            db.commit()
        route=client.get(route_url,headers=headers[0])
        assert route.status_code==200,route.text
        assert route.json()["merchant_sub_id"]=="TEST-TENANT"
        assert route.json()["application_id"]==aid
        assert route.json()["settlement_model"]=="provider_direct"
        assert route.headers["cache-control"]=="no-store"
        assert all(route.json()[flag] is False for flag in ("provider_certified","bank_accounts_verified",
            "mandate_verified","execution_authorized","dispatch_enabled","posting_enabled","live_enabled"))
        assert "CertificateID" not in route.text and "recurring_application_id" not in route.text
        assert client.get(route_url,headers=headers[1]).status_code==409
        preview_url=url+"/loan-repayment-preview"
        from zoneinfo import ZoneInfo
        snapshot={"loan_reference":"fixture-loan","installment_reference":"fixture-installment",
            "snapshot_version":1,"currency":"LSL","outstanding_minor":75000,
            "installment_remaining_minor":100000,"requested_minor":100000,
            "mandate_remaining_minor":150000,"mandate_maximum_minor":100000,
            "partial_amount_allowed":True,"prior_attempt":"none","mandate_state":"active",
            "due_on":datetime.now(ZoneInfo("Africa/Maseru")).date().isoformat(),
            "confirm_synthetic_only":True}
        assert client.post(preview_url,json=snapshot).status_code==401
        assert client.post(preview_url,json=snapshot,headers=headers[2]).status_code==403
        preview=client.post(preview_url,json=snapshot,headers=headers[0])
        assert preview.status_code==200,preview.text
        result=preview.json()
        assert result["planned_minor"]==75000 and result["outcome"]=="offline_plan_prepared"
        assert result["source"]=="caller_supplied_synthetic_snapshot"
        assert all(result[k] is False for k in ("balance_verified","mandate_verified",
            "idempotency_reserved","provider_certified","dispatch_enabled","posting_enabled",
            "retry_authorized","execution_authorized"))
        assert preview.headers["cache-control"]=="no-store"
        assert snapshot["loan_reference"] not in preview.text
        assert snapshot["installment_reference"] not in preview.text
        assert client.post(preview_url,json=snapshot,headers=headers[0]).json()==result
        other=client.post(preview_url,json=snapshot,headers=headers[1]).json()
        assert other["snapshot_fingerprint"]!=result["snapshot_fingerprint"]
        assert client.post(preview_url,json={**snapshot,"snapshot_version":2},headers=headers[0]).json()["snapshot_fingerprint"]!=result["snapshot_fingerprint"]
        for field,value,outcome in (
            ("outstanding_minor",0,"nothing_due"),("mandate_state","revoked","mandate_unavailable"),
            ("mandate_state","unverified","mandate_unavailable"),("prior_attempt","unknown","reconcile_original"),
            ("prior_attempt","declined","retry_not_authorized"),("partial_amount_allowed",False,"amount_change_requires_permission"),
            ("due_on","2000-01-01","outside_due_date"),("mandate_remaining_minor",0,"mandate_limit_reached")):
            blocked=client.post(preview_url,json={**snapshot,field:value},headers=headers[0])
            assert blocked.status_code==200,blocked.text
            assert blocked.json()["outcome"]==outcome and blocked.json()["planned_minor"]==0
        for invalid in ({"outstanding_minor":-1},{"requested_minor":True},{"due_on":"2027-02-31"},
                        {"confirm_synthetic_only":False},{"payment_token":"private-fixture"}):
            rejected=client.post(preview_url,json={**snapshot,**invalid},headers=headers[0])
            assert rejected.status_code==422 and "private-fixture" not in rejected.text
        with Session(engine) as db:
            for model in (CollectionDraft,PaymentIntent,JournalEntry):
                assert db.scalar(select(func.count()).select_from(model))==0
        # Authenticated lender claims remain separate from card authority.
        from database.models.collection import LenderRepaymentSnapshot
        from uuid import uuid4
        snapshots=url+"/lender-snapshots"
        loan=str(uuid4())
        statement={"customer_id":customer_id,"loan_reference":loan,
            "installment_reference":str(uuid4()),"version":1,
            "as_of":snapshot["due_on"],"due_on":snapshot["due_on"],
            "outstanding_minor":75000,"installment_remaining_minor":50000,
            "currency":"LSL","confirm_synthetic_only":True}
        location=snapshots+"/"+loan
        assert client.post(snapshots,json=statement).status_code==401
        assert client.post(snapshots,json=statement,headers=headers[2]).status_code==403
        assert client.post(snapshots,json=statement,headers=headers[1]).status_code==409
        assert client.get(location,headers=headers[0]).status_code==404
        assert client.post(snapshots,json={**statement,"version":2},headers=headers[0]).status_code==409
        for invalid in ({"version":True},{"outstanding_minor":-1},
                {"installment_remaining_minor":75001},{"currency":"ZAR"},
                {"bank_balance":75000},{"consent_verified":True},{"confirm_synthetic_only":False},
                {"due_on":"2026-02-30"}):
            assert client.post(snapshots,json={**statement,**invalid},headers=headers[0]).status_code==422
        assert client.post(snapshots,json={**statement,"as_of":"2000-01-01"},headers=headers[0]).status_code==409
        recorded=client.post(snapshots,json=statement,headers=headers[0])
        assert recorded.status_code==200,recorded.text
        evidence=recorded.json()
        assert evidence["version"]==1 and evidence["outstanding_minor"]==75000
        assert evidence["source"]=="authenticated_test_application_assertion"
        assert evidence["current_business_date"] is True
        assert all(evidence[k] is False for k in ("debt_verified","consent_verified","balance_verified",
            "execution_authorized","dispatch_enabled","posting_enabled"))
        assert recorded.headers["cache-control"]=="no-store"
        assert client.post(snapshots,json=statement,headers=headers[0]).json()==evidence
        assert client.get(location,headers=headers[0]).json()==evidence
        assert client.get(location,headers=headers[1]).status_code==404
        assert client.get(location,headers=headers[2]).status_code==403
        assert client.post(snapshots,json={**statement,"outstanding_minor":80000},headers=headers[0]).status_code==409
        assert client.post(snapshots,json={**statement,"version":3},headers=headers[0]).status_code==409
        with Session(engine) as db:
            other_customer=register_customer(db,**scope,key="other-customer-key",external_reference="other-customer-fixture")
            other_customer_id=other_customer.id
            db.commit()
        assert client.post(snapshots,json={**statement,"version":2,"customer_id":other_customer_id},headers=headers[0]).status_code==409
        revised={**statement,"version":2,"outstanding_minor":25000,"installment_remaining_minor":25000}
        newer=client.post(snapshots,json=revised,headers=headers[0])
        assert newer.status_code==200,newer.text
        assert newer.json()["version"]==2 and newer.json()["fingerprint"]!=evidence["fingerprint"]
        assert client.get(location,headers=headers[0]).json()==newer.json()
        assert client.post(snapshots,json=statement,headers=headers[0]).status_code==409
        with Session(engine) as db:
            history=db.scalars(select(LenderRepaymentSnapshot).order_by(LenderRepaymentSnapshot.version)).all()
            assert [(r.version,r.outstanding_minor,r.submitted_by_key_id) for r in history]==[(1,75000,kid),(2,25000,kid)]
            for model in (CollectionDraft,PaymentIntent,JournalEntry):
                assert db.scalar(select(func.count()).select_from(model))==0
        assert client.get(url).status_code==401
        assert client.get(url,headers=headers[2]).status_code==403
        assert client.post("/api/v1/payment-intents",headers=headers[0]).status_code==403
        assert client.post(url,json={**data,"instrument":{**data["instrument"],"payment_token":"tok_"+"z"*24}},headers=headers[0]).status_code==409
        r=client.post(url,json=data,headers=headers[0])
        assert r.status_code==200,r.text
        row=r.json()
        assert r.headers["cache-control"]=="no-store"
        assert row["dispatch_enabled"] is False and row["posting_enabled"] is False
        assert data["instrument"]["payment_token"] not in r.text
        assert client.post(url,json=data,headers=headers[0]).json()==row
        assert client.post(url,json={**data,"amount":"2001"},headers=headers[0]).status_code==409
        path=url+"/"+row["id"]
        assert client.get(path,headers=headers[1]).status_code==404
        assert client.get(url,headers=headers[1]).json()==[]
        assert client.post(path+"/cancel",json={"version":0},headers=headers[1]).status_code==404
        assert client.get(url,headers=headers[0]).json()==[row]
        invalid=client.post(url,json={**data,"instrument":{**data["instrument"],"cvv":"sensitive-fixture"}},headers=headers[0])
        assert invalid.status_code==422 and "sensitive-fixture" not in invalid.text
        assert client.post(path+"/cancel",json={"version":0},headers=headers[0]).json()["state"]=="cancelled"
        assert client.post(path+"/cancel",json={"version":0},headers=headers[0]).status_code==409
        assert client.post(url,json=data,headers=headers[0]).json()["state"]=="cancelled"
        # PayFac loan hold binds the latest authenticated lender revision to an
        # existing due installment and card draft; never creates a payment.
        from datetime import date
        from services.card_consents import register_consent_fixture
        from services.card_installments import plan_installment
        from services.loan_repayment_holds import transition_loan_fixture
        from database.models import CardInstallment
        from database.models.collection import LoanRepaymentHold
        from database.models.iveri_payfac import IVeriPayfacLoanBinding, IVeriPayfacInstallmentRoute
        import httpx

        def no_network(*args, **kwargs):
            raise AssertionError("Offline loan reconciliation cannot access a provider")
        monkeypatch.setattr(httpx.HTTPTransport,"handle_request",no_network)
        today=date.fromisoformat(snapshot["due_on"])
        with Session(engine) as db:
            consent=register_consent_fixture(db,**scope,customer_id=customer_id,
                public_token=public_token,reference="payfac-loan-fixture",evidence_sha256="a"*64,
                maximum_minor=50000,starts_on=today,ends_on=today,frequency="once")
            item=plan_installment(db,**scope,customer_id=customer_id,consent_id=consent.id,
                due_on=today,amount_minor=25000)
            item_id=item.id
            db.commit()
        loan_ref=str(uuid4())
        claim={**statement,"loan_reference":loan_ref,"installment_reference":item_id,
            "outstanding_minor":30000,"installment_remaining_minor":25000}
        claim_response=client.post(snapshots,json=claim,headers=headers[0])
        assert claim_response.status_code==200,claim_response.text
        claim_result=claim_response.json()
        draft=client.post(url,json={**data,"amount":"250","reference":"payfac-loan-draft"},
            headers={**headers[0],"Idempotency-Key":"payfac-loan-draft"})
        assert draft.status_code==200,draft.text
        draft_id=draft.json()["id"]
        holds_url=url+"/payfac-loan-holds"
        held_url=holds_url+"/"+loan_ref
        hold_request={"loan_reference":loan_ref,"draft_id":draft_id,"expected_snapshot_version":1,
            "expected_snapshot_fingerprint":claim_result["fingerprint"],"expected_installment_version":0,
            "confirm_synthetic_only":True}
        assert client.get(held_url,headers=headers[0]).status_code==404
        assert client.post(holds_url,json=hold_request).status_code==401
        assert client.post(holds_url,json=hold_request,headers=headers[2]).status_code==403
        assert client.post(holds_url,json=hold_request,headers=headers[1]).status_code==409
        for invalid in ({"loan_reference":str(uuid4())},{"draft_id":str(uuid4())},
                        {"expected_snapshot_version":2},{"expected_snapshot_fingerprint":"0"*64},
                        {"expected_installment_version":1}):
            assert client.post(holds_url,json={**hold_request,**invalid},headers=headers[0]).status_code==409
        for invalid in ({"merchant_id":scope["merchant_id"]},{"amount_minor":1},{"execution_authorized":True}):
            assert client.post(holds_url,json={**hold_request,**invalid},headers=headers[0]).status_code==422
        # A newer lender assertion supersedes the original before reservation.
        mismatched=client.post(snapshots,json={**claim,"version":2,"installment_remaining_minor":20000},
            headers=headers[0]).json()
        assert client.post(holds_url,json=hold_request,headers=headers[0]).status_code==409
        assert client.post(holds_url,json={**hold_request,"expected_snapshot_version":2,
            "expected_snapshot_fingerprint":mismatched["fingerprint"]},headers=headers[0]).status_code==409
        updated=client.post(snapshots,json={**claim,"version":3},headers=headers[0]).json()
        hold_request.update(expected_snapshot_version=3,expected_snapshot_fingerprint=updated["fingerprint"])
        with Session(engine) as db:
            assert db.get(CardInstallment,item_id).state=="planned"
            assert db.scalar(select(func.count()).select_from(LoanRepaymentHold))==0
            assert db.get(IVeriPayfacInstallmentRoute,item_id) is None
        held=client.post(holds_url,json=hold_request,headers=headers[0])
        assert held.status_code==200,held.text
        record=held.json()
        assert record["loan_reference"]==loan_ref and record["installment_reference"]==item_id
        assert record["amount_minor"]==25000 and record["snapshot_version"]==3
        assert record["snapshot_fingerprint"]==updated["fingerprint"]
        assert record["reconciliation_status"]=="awaiting_provider_evidence" and record["snapshot_is_latest"]
        assert record["payfac_route"]["merchant_sub_id"]=="TEST-TENANT"
        assert all(record[k] is False for k in ("payment_verified","settlement_verified","debt_verified",
            "mandate_verified","execution_authorized","dispatch_enabled","posting_enabled","retry_authorized","live_enabled"))
        assert public_token not in held.text and "CertificateID" not in held.text
        assert held.headers["cache-control"]=="no-store"
        assert client.post(holds_url,json=hold_request,headers=headers[0]).json()==record
        assert client.get(held_url,headers=headers[0]).json()==record
        assert client.get(held_url,headers=headers[1]).status_code==404
        assert client.post(url+"/"+draft_id+"/cancel",json={"version":0},headers=headers[0]).status_code==409
        # Current lender assertions can change; the frozen route and hold remain
        # tied to the original snapshot and never authorize another debit.
        newer=client.post(snapshots,json={**claim,"version":4,"outstanding_minor":0,
            "installment_remaining_minor":0},headers=headers[0])
        assert newer.status_code==200,newer.text
        assert client.get(held_url,headers=headers[0]).json()["snapshot_is_latest"] is False
        assert client.post(holds_url,json={**hold_request,"expected_snapshot_version":4,
            "expected_snapshot_fingerprint":newer.json()["fingerprint"]},headers=headers[0]).status_code==409
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(IVeriPayfacLoanBinding))==1
            db.get(IVeriPayfacProfile,aid).state="suspended"
            db.flush()
            transition_loan_fixture(db,**scope,hold_id=record["id"],expected_version=0,
                event="review_required",reason="unknown_outcome")
            db.commit()
        review=client.get(held_url,headers=headers[0]).json()
        assert review["reconciliation_status"]=="review_required" and review["retry_authorized"] is False
        assert review["payfac_route"]==record["payfac_route"]
        with Session(engine) as db:
            transition_loan_fixture(db,**scope,hold_id=record["id"],expected_version=1,
                event="cancelled_offline",reason="operator_cancelled")
            db.commit()
        cancelled=client.get(held_url,headers=headers[0]).json()
        assert cancelled["reconciliation_status"]=="cancelled_offline"
        assert cancelled["loan_hold_released"] is False and cancelled["payment_verified"] is False
        assert client.post(holds_url,json=hold_request,headers=headers[0]).json()==cancelled
        assert client.get(held_url,headers=headers[1]).status_code==404
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(CollectionDraft))==2
            assert db.scalar(select(func.count()).select_from(PaymentIntent))==0
            assert db.scalar(select(func.count()).select_from(JournalEntry))==0
            db.get(TenantMerchantContract,cid).expires_at=datetime.now(timezone.utc)-timedelta(days=1)
            db.commit()
        assert client.get(url,headers=headers[0]).status_code==403
        with Session(engine) as db:
            db.get(TenantMerchantContract,cid).expires_at=None
            db.get(ApiKey,kid).scopes=[SCOPE,"*"]
            db.commit()
        assert client.get(url,headers=headers[0]).status_code==403
        with Session(engine) as db:
            db.get(ApiKey,kid).scopes=[SCOPE]
            db.get(Application,aid).status="inactive"
            db.commit()
        assert client.get(url,headers=headers[0]).status_code==401
        with Session(engine) as db:
            db.get(Application,aid).status="active"
            db.get(ApiKey,kid).revoked_at=datetime.now(timezone.utc)
            db.commit()
        assert client.get(url,headers=headers[0]).status_code==401
    engine.dispose()
