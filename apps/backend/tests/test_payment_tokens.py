import pytest
from services.card_installment_fees import freeze_installment_fee
from providers.iveri.commission_reporting import commission_statement
from datetime import datetime, timezone
from decimal import Decimal
from database.models.iveri import IVeriAgreement
from zoneinfo import ZoneInfo
from services.card_pos_fees import freeze_pos_fee, fee_payload
from database.models.collection import CollectionTokenBinding
from services.card_pos import register_terminal_fixture, prepare_sale, revoke_terminal, preview_pos_fee
from services.card_payment_requests import create_request, inspect_request, cancel_request, request_payload
from services.card_batches import prepare_batch_run, get_batch
from services.card_installments import plan_installment, reserve_installment, cancel_installment
from services.card_due_worker import discover_due, prepare_due
from datetime import date
from database.schemas.collections import CollectionRequest
from services.collection_drafts import create_collection_draft
from services.collection_binding import inspect_bound_collection
from services.card_consents import register_consent_fixture,inspect_consent_fixture,revoke_consent_fixture
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from database.base import Base
from database.config.config import settings
from database.models import Merchant,Application,ProviderConfiguration
from providers.iveri.authentication import DigestCredentials
from providers.iveri.config import IVeriTestConfig
from providers.iveri.cards import CardToken
from providers.iveri.credential_binding import seal_credentials
from services.payment_customers import register_customer,disable_customer
from services.payment_tokens import register_fixture,resolve_fixture,revoke_fixture,token_payload


def test_token_security(monkeypatch):
    monkeypatch.setattr(settings,"DATA_ENCRYPTION_KEY","synthetic-test-encryption-key-only-12345")
    engine=create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        m=Merchant(name="Synthetic",slug="token-fixture")
        db.add(m);db.flush()
        a=Application(merchant_id=m.id,name="Test",environment="test")
        db.add(a);db.flush()
        scope=dict(merchant_id=m.id,application_id=a.id)
        c=register_customer(db,**scope,key="one",external_reference="one")
        d=register_customer(db,**scope,key="two",external_reference="two")
        creds=DigestCredentials(IVeriTestConfig("11111111-1111-4111-8111-111111111111",
            "22222222-2222-4222-8222-222222222222"),"synthetic-secret")
        cfg=ProviderConfiguration(**scope,provider="iveri",environment="sandbox",mode="disabled",enabled=False,
            api_key_ciphertext=seal_credentials(creds,**scope))
        db.add(cfg);db.flush()
        terminal_terms=dict(**scope,device_make="Synthetic",device_model="Fixture",device_serial="TEST-001",terminal_code="POS01")
        terminal=register_terminal_fixture(db,**terminal_terms)
        assert register_terminal_fixture(db,**terminal_terms).id==terminal.id
        sale_terms=dict(**scope,terminal_id=terminal.id,key="sale-one",reference="sale-one",amount_minor=100000)
        sale=prepare_sale(db,**sale_terms)
        assert prepare_sale(db,**sale_terms).id==sale.id
        fees=preview_pos_fee(sale,provider_cost_minor=1500)
        assert fees["commission_minor"]==750
        assert fees["merchant_net_minor"]==97750
        assert fees["execution_authorized"] is False
        with pytest.raises(ValueError):
            prepare_sale(db,**{**sale_terms,"amount_minor":1})
        with pytest.raises(ValueError):
            prepare_sale(db,**{**sale_terms,"merchant_id":"wrong"})
        with pytest.raises(ValueError):
            prepare_sale(db,**{**sale_terms,"key":"sale-two"})
        quote_terms=dict(**scope,terminal_id=terminal.id,sale_id=sale.id,provider_cost_minor=1500)
        snapshot=freeze_pos_fee(db,**quote_terms)
        assert fee_payload(snapshot)["merchant_net_minor"]==97750
        assert snapshot.commission_minor==750
        assert freeze_pos_fee(db,**quote_terms).sale_id==sale.id
        with pytest.raises(ValueError):
            freeze_pos_fee(db,**{**quote_terms,"provider_cost_minor":1501})
        with pytest.raises(ValueError):
            freeze_pos_fee(db,**{**quote_terms,"merchant_id":"wrong"})
        revoke_terminal(db,**scope,terminal_id=terminal.id,expected_version=0)
        assert freeze_pos_fee(db,**quote_terms).commission_minor==750
        with pytest.raises(ValueError):
            prepare_sale(db,**{**sale_terms,"key":"sale-three","reference":"sale-three"})
        with pytest.raises(ValueError):
            revoke_terminal(db,**scope,terminal_id=terminal.id,expected_version=0)
        token=CardToken("33333333-3333-4333-8333-333333333333","1234........5678","1229")
        args=dict(**scope,customer_id=c.id)
        request_terms=dict(**args,key="link-one",reference="link-one",amount_minor=200000,
            today=date(2026,12,4),expires_on=date(2026,12,31))
        link=create_request(db,**request_terms)
        assert create_request(db,**request_terms).id==link.id
        with pytest.raises(ValueError):
            create_request(db,**{**request_terms,"amount_minor":1})
        with pytest.raises(ValueError):
            create_request(db,**{**request_terms,"key":"link-two","expires_on":date(2027,2,1)})
        check=dict(**scope,request_id=link.id,today=date(2026,12,4))
        assert inspect_request(db,**check)["checkout_url"] is None
        assert request_payload(link,date(2026,12,31))["state"]=="expired"
        with pytest.raises(ValueError):
            inspect_request(db,**{**check,"today":date(2026,12,31)})
        with pytest.raises(ValueError):
            inspect_request(db,**{**check,"merchant_id":"wrong"})
        cancel_request(db,**scope,request_id=link.id,expected_version=0)
        with pytest.raises(ValueError):
            inspect_request(db,**check)
        assert create_request(db,**request_terms).state=="cancelled"
        row=register_fixture(db,**args,token=token)
        assert register_fixture(db,**args,token=token).id==row.id
        lookup=dict(**args,public_token=row.public_token)
        assert resolve_fixture(db,**lookup)==token
        draft=create_collection_draft(db,**scope,key="collection-one",request=CollectionRequest.model_validate({
            "amount":"10.00","reference":"collection-one","instrument":{"type":"card",
            "customer_id":c.id,"payment_token":row.public_token}}))
        bound=dict(**scope,draft_id=draft.id)
        assert inspect_bound_collection(db,**bound)["execution_authorized"] is False
        alternate=register_fixture(db,**{**args,"customer_id":d.id},
            token=CardToken("44444444-4444-4444-8444-444444444444","4321........8765","1229"))
        binding=db.get(CollectionTokenBinding,draft.id)
        binding.token_id=alternate.id;db.flush()
        with pytest.raises(ValueError,match="binding mismatch"):
            inspect_bound_collection(db,**bound)
        binding.token_id=row.id;db.flush()
        assert inspect_bound_collection(db,**bound)["local_binding_valid"]
        consent=register_consent_fixture(db,**lookup,reference="consent-one",evidence_sha256="a"*64,
            maximum_minor=1000,starts_on=date(2026,12,1),ends_on=date(2027,12,1),frequency="monthly")
        inspection=dict(**bound,consent_id=consent.id,due_on=date(2026,12,4))
        assert inspect_consent_fixture(db,**inspection)["consent_verified"] is False
        with pytest.raises(ValueError):
            inspect_consent_fixture(db,**{**inspection,"due_on":date(2028,1,1)})
        terms=dict(**args,consent_id=consent.id,due_on=date(2026,12,4),amount_minor=1000)
        installment=plan_installment(db,**terms)
        assert plan_installment(db,**terms).id==installment.id
        with pytest.raises(ValueError):
            plan_installment(db,**{**terms,"due_on":date(2026,12,5)})
        with pytest.raises(ValueError):
            plan_installment(db,**{**terms,"amount_minor":1001})
        future=plan_installment(db,**{**terms,"due_on":date(2027,1,4)})
        assert discover_due(db,**scope,today=date(2026,12,3))==[]
        batch=prepare_batch_run(db,**scope,key="batch-one",today=date(2026,12,4),limit=200)
        assert batch["reserved_count"]==1 and batch["reserved_minor"]==1000
        assert batch["execution_authorized"] is False
        assert prepare_batch_run(db,**scope,key="batch-one",today=date(2026,12,4),limit=200)==batch
        assert get_batch(db,**scope,batch_id=batch["id"])==batch
        with pytest.raises(ValueError):
            prepare_batch_run(db,**scope,key="batch-one",today=date(2026,12,4),limit=100)
        with pytest.raises(ValueError):
            get_batch(db,**{**scope,"merchant_id":"wrong"},batch_id=batch["id"])
        assert prepare_batch_run(db,**scope,key="batch-two",today=date(2026,12,4))["reserved_count"]==0
        result={"execution_authorized":False,"items":[{"state":x["outcome"]} for x in batch["items"]]}
        assert result["execution_authorized"] is False
        assert result["items"][0]["state"]=="reserved"
        assert len(result["items"])==1
        assert prepare_due(db,**scope,today=date(2026,12,4))["items"]==[]
        assert future.state=="planned"
        fee_args=dict(**scope,installment_id=installment.id,provider_cost_minor=5)
        batch_fee=freeze_installment_fee(db,**fee_args)
        assert batch_fee.operation=="batch" and batch_fee.commission_minor==10
        assert batch_fee.batch_item_id is not None
        assert freeze_installment_fee(db,**fee_args).installment_id==installment.id
        with pytest.raises(ValueError):
            freeze_installment_fee(db,**{**fee_args,"provider_cost_minor":6})
        with pytest.raises(ValueError):
            freeze_installment_fee(db,**{**fee_args,"merchant_id":"wrong"})
        agreement=IVeriAgreement(merchant_id=m.id,version=1,status="approved",
            card_rate=Decimal("0.6"),recurring_rate=Decimal("0.5"),batch_rate=Decimal("0.8"),
            pos_rate=Decimal("0.4"),refund_fee=Decimal("7.25"),
            proposed_by="fixture-proposer",approved_by="fixture-reviewer",
            approved_at=datetime.now(timezone.utc))
        db.add(agreement);db.flush()
        assert prepare_due(db,**scope,today=date(2027,1,4))["items"][0]["state"]=="reserved"
        recurring_fee=freeze_installment_fee(db,**scope,installment_id=future.id,provider_cost_minor=5)
        assert recurring_fee.operation=="recurring" and recurring_fee.batch_item_id is None
        assert recurring_fee.commission_minor==5
        assert recurring_fee.agreement_id==agreement.id and recurring_fee.agreement_version==1
        assert freeze_installment_fee(db,**fee_args).commission_minor==10
        stamp=batch_fee.created_at
        local_day=(stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)).astimezone(ZoneInfo("Africa/Maseru")).date()
        report=commission_statement(db,**scope,starts_on=local_day,ends_on=local_day)
        assert sorted(x["operation"] for x in report["lines"])==["batch","pos","recurring"]
        assert report["billable_minor"]==0 and report["recognized_revenue_minor"]==0
        with pytest.raises(ValueError):
            reserve_installment(db,**scope,installment_id=installment.id,draft_id=draft.id,
                today=date(2026,12,4),expected_version=0)
        cancel_installment(db,**args,installment_id=installment.id,expected_version=1)
        assert installment.state=="cancelled"
        assert freeze_installment_fee(db,**fee_args).operation=="batch"
        revoke_consent_fixture(db,**args,consent_id=consent.id,expected_version=0)
        assert discover_due(db,**scope,today=date(2027,1,4))==[]
        with pytest.raises(ValueError):
            inspect_consent_fixture(db,**inspection)
        assert token.transaction_index not in row.ciphertext
        assert token.masked_pan not in str(token_payload(row))
        assert token_payload(row)["payment_enabled"] is False
        with pytest.raises(ValueError):
            register_fixture(db,**{**args,"customer_id":d.id},token=token)
        with pytest.raises(ValueError):
            resolve_fixture(db,**{**lookup,"customer_id":d.id})
        original=row.ciphertext
        row.ciphertext="invalid";db.flush()
        with pytest.raises(ValueError):
            resolve_fixture(db,**lookup)
        row.ciphertext=original;db.flush()
        old=cfg.api_key_ciphertext
        cfg.api_key_ciphertext=seal_credentials(creds,**scope);db.flush()
        with pytest.raises(ValueError):
            resolve_fixture(db,**lookup)
        cfg.api_key_ciphertext=old;db.flush()
        assert disable_customer(db,**args,expected_version=0)
        with pytest.raises(ValueError):
            resolve_fixture(db,**lookup)
        assert revoke_fixture(db,**lookup,expected_version=0).ciphertext is None
        with pytest.raises(ValueError):
            revoke_fixture(db,**lookup,expected_version=0)
        assert row.state=="revoked"
        with pytest.raises(ValueError):
            inspect_bound_collection(db,**bound)
    engine.dispose()


def test_durable_loan_hold(monkeypatch,tmp_path):
    from datetime import date
    from sqlalchemy import select,func
    from database.models.collection import LoanRepaymentHold
    from database.schemas.collections import LoanRepaymentPreview
    from services.loan_repayment_holds import reserve_loan_fixture,list_loan_holds
    monkeypatch.setattr(settings,"DATA_ENCRYPTION_KEY","synthetic-test-encryption-key-only-12345")
    engine=create_engine("sqlite:///"+str(tmp_path/"loan-holds.sqlite"))
    Base.metadata.create_all(engine)
    day=date(2026,12,4)
    with Session(engine) as db:
        merchant=Merchant(name="Loan fixture",slug="loan-hold-fixture")
        db.add(merchant);db.flush()
        app=Application(merchant_id=merchant.id,name="Loan test",environment="test")
        db.add(app);db.flush()
        scope=dict(merchant_id=merchant.id,application_id=app.id)
        customer=register_customer(db,**scope,key="fixture-customer",external_reference="fixture-customer")
        creds=DigestCredentials(IVeriTestConfig("11111111-1111-4111-8111-111111111111",
            "22222222-2222-4222-8222-222222222222"),"synthetic-secret")
        db.add(ProviderConfiguration(**scope,provider="iveri",environment="sandbox",mode="disabled",
            enabled=False,api_key_ciphertext=seal_credentials(creds,**scope)))
        db.flush()
        token=register_fixture(db,**scope,customer_id=customer.id,
            token=CardToken("33333333-3333-4333-8333-333333333333","1234........5678","1229"))
        consent=register_consent_fixture(db,**scope,customer_id=customer.id,public_token=token.public_token,
            reference="fixture-loan-consent",evidence_sha256="a"*64,maximum_minor=1000,
            starts_on=day,ends_on=date(2027,12,4),frequency="monthly")
        def prepare(due,ref):
            installment=plan_installment(db,**scope,customer_id=customer.id,consent_id=consent.id,
                due_on=due,amount_minor=750)
            draft=create_collection_draft(db,**scope,key=ref,request=CollectionRequest.model_validate({
                "amount":"7.50","reference":ref,"instrument":{"type":"card",
                "customer_id":customer.id,"payment_token":token.public_token}}))
            return installment,draft
        item,draft=prepare(day,"fixture-one")
        snapshot=LoanRepaymentPreview.model_validate(dict(loan_reference="fixture-loan",
            installment_reference="fixture-one",snapshot_version=1,currency="LSL",
            outstanding_minor=750,installment_remaining_minor=1000,requested_minor=1000,
            mandate_remaining_minor=1500,mandate_maximum_minor=1000,partial_amount_allowed=True,
            prior_attempt="none",mandate_state="active",due_on=day.isoformat(),confirm_synthetic_only=True))
        args=dict(**scope,installment_id=item.id,draft_id=draft.id,snapshot=snapshot,today=day,expected_version=0)
        with pytest.raises(ValueError):
            reserve_loan_fixture(db,**{**args,"merchant_id":"other"})
        result=reserve_loan_fixture(db,**args)
        assert result["amount_minor"]==750 and result["state"]=="held"
        assert not any(result[k] for k in ("balance_verified","mandate_verified","dispatch_enabled",
            "posting_enabled","execution_authorized","retry_authorized"))
        assert item.state=="reserved"
        with pytest.raises(ValueError):
            reserve_loan_fixture(db,**args)
        later=date(2027,1,4)
        second,second_draft=prepare(later,"fixture-two")
        changed=LoanRepaymentPreview.model_validate({**snapshot.model_dump(),"due_on":later.isoformat(),
            "installment_reference":"fixture-two","snapshot_version":2})
        with pytest.raises(ValueError):
            reserve_loan_fixture(db,**{**args,"installment_id":second.id,"draft_id":second_draft.id,
                "snapshot":changed,"today":later})
        assert second.state=="planned"
        from services.loan_repayment_holds import transition_loan_fixture,inspect_loan_lifecycle
        from services.collection_drafts import cancel_collection_draft
        lifecycle=dict(**scope,hold_id=result["id"])
        assert not cancel_collection_draft(db,**scope,draft_id=draft.id,expected_version=0)
        with pytest.raises(ValueError):
            cancel_installment(db,**scope,customer_id=customer.id,installment_id=item.id,expected_version=1)
        assert inspect_loan_lifecycle(db,**lifecycle)["lifecycle_state"]=="held"
        with pytest.raises(ValueError):
            transition_loan_fixture(db,**{**lifecycle,"merchant_id":"other"},expected_version=0,
                event="review_required",reason="unknown_outcome")
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from types import SimpleNamespace
        from database.session import get_db
        from core.access_control import get_current_active_user
        from routers.iveri_admin import router
        from database.models import AuditLog,JournalEntry,PaymentIntent
        api=FastAPI()
        api.include_router(router)
        actor=SimpleNamespace(id="synthetic-admin",role="developer")
        def session():
            with Session(engine) as other:
                yield other
        api.dependency_overrides[get_db]=session
        api.dependency_overrides[get_current_active_user]=lambda:actor
        url=f'/admin/iveri/merchants/{scope["merchant_id"]}/applications/{scope["application_id"]}/loan-holds'
        transition=url+"/"+result["id"]+"/transition"
        review_data=dict(expected_version=0,event="review_required",reason="unknown_outcome",confirm_offline_only=True)
        db.commit()
        with TestClient(api) as client:
            assert client.get(url).status_code==403
            assert client.post(transition,json=review_data).status_code==403
            actor.role="platform_admin"
            assert client.get(url.replace(scope["merchant_id"],"other")).status_code==404
            first=client.get(url+"?limit=50&offset=0")
            assert first.status_code==200,first.text
            assert first.headers["cache-control"]=="no-store"
            assert first.json()["items"][0]["lifecycle_state"]=="held"
            assert "fixture-loan" not in first.text and "fixture-one" not in first.text
            assert client.get(url+"?limit=50&offset=1").json()["items"]==[]
            assert client.get(url+"?limit=101").status_code==409
            assert client.post(transition,json={**review_data,"confirm_offline_only":False}).status_code==422
            assert client.post(transition,json={**review_data,"private_field":"private-fixture"}).status_code==422
            review_response=client.post(transition,json=review_data)
            assert review_response.status_code==200,review_response.text
            review=review_response.json()
            assert client.post(transition,json=review_data).status_code==409
            assert client.get(url).json()["items"]==[review]
        db.expire_all()
        assert review["lifecycle_version"]==1 and not review["payment_verified"]
        assert db.scalar(select(func.count()).select_from(AuditLog).where(
            AuditLog.action=="iveri.loan_hold.transitioned"))==1
        assert db.scalar(select(func.count()).select_from(JournalEntry))==0
        assert db.scalar(select(func.count()).select_from(PaymentIntent))==0
        with pytest.raises(ValueError):
            transition_loan_fixture(db,**lifecycle,expected_version=0,
                event="cancelled_offline",reason="operator_cancelled")
        cancelled=transition_loan_fixture(db,**lifecycle,expected_version=1,
            event="cancelled_offline",reason="operator_cancelled")
        assert cancelled["lifecycle_state"]=="cancelled_offline"
        assert cancelled["lifecycle_version"]==2 and len(cancelled["history"])==2
        assert item.state=="cancelled" and draft.state=="cancelled"
        assert not any(cancelled[k] for k in ("loan_hold_released","payment_verified",
            "execution_authorized","retry_authorized","posting_enabled"))
        with pytest.raises(ValueError):
            transition_loan_fixture(db,**lifecycle,expected_version=1,
                event="cancelled_offline",reason="operator_cancelled")
        with pytest.raises(ValueError):
            reserve_loan_fixture(db,**{**args,"installment_id":second.id,"draft_id":second_draft.id,
                "snapshot":changed,"today":later})
        db.commit()
    with Session(engine) as db:
        assert list_loan_holds(db,**scope)==[result]
        assert inspect_loan_lifecycle(db,**lifecycle)==cancelled
        assert db.scalar(select(func.count()).select_from(LoanRepaymentHold))==1
        with pytest.raises(ValueError):
            list_loan_holds(db,**{**scope,"merchant_id":"other"})
    engine.dispose()



def test_payfac_due_reservations_keep_company_identity(monkeypatch, tmp_path):
    """The same offline worker reserves for two tenants without moving tokens."""
    from uuid import uuid4
    from sqlalchemy import select, func
    from database.models import (PlatformMerchantSettings, CollectionDraft, CardInstallment,
        PaymentIntent, JournalEntry, PaymentToken)
    from database.models.iveri_payfac import (IVeriPayfacProfile,
        IVeriPayfacRecurringMapping, IVeriPayfacInstallmentRoute)
    from providers.iveri.environment_profiles import ProfileInput, save_profile, revoke_profile
    from services.payfac_installment_routes import route_payload
    import httpx

    def no_network(*args, **kwargs):
        raise AssertionError("Offline worker cannot access a payment provider")
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", no_network)
    monkeypatch.setattr(settings, "DATA_ENCRYPTION_KEY", "synthetic-test-encryption-key-only-12345")
    engine = create_engine("sqlite:///" + str(tmp_path / "payfac-due.sqlite"))
    Base.metadata.create_all(engine)
    day, next_day = date(2027, 1, 4), date(2027, 2, 4)
    with Session(engine) as db:
        master, alpha, beta = [Merchant(name=n, slug="payfac-due-"+n.lower())
                               for n in ("Master", "Alpha", "Beta")]
        db.add_all([master, alpha, beta]); db.flush()
        initial = Application(merchant_id=master.id, name="Initial", environment="test")
        recurring = Application(merchant_id=master.id, name="Recurring", environment="test")
        apps = [Application(merchant_id=m.id, name="Test", environment="test") for m in (alpha,beta)]
        db.add_all([initial, recurring, *apps]); db.flush()
        db.add(PlatformMerchantSettings(merchant_id=master.id,active=True))
        for app, product in ((initial,"collections"),(recurring,"recurring")):
            save_profile(db,merchant_id=master.id,application_id=app.id,environment="sandbox",
                data=ProfileInput(expected_version=0,certificate_id=uuid4(),
                    provider_application_id=uuid4(),authentication="legacy",products=[product]))
        scopes, ids, token_rows = [], [], []
        proposer, reviewer = str(uuid4()), str(uuid4())
        for m, app, sub in zip((alpha,beta), apps, ("TEST-ALPHA","TEST-BETA")):
            scope = dict(merchant_id=m.id, application_id=app.id)
            scopes.append(scope)
            customer = register_customer(db,**scope,key="borrower",external_reference="borrower")
            creds = DigestCredentials(IVeriTestConfig(str(uuid4()),str(uuid4())),"synthetic-secret")
            db.add(ProviderConfiguration(**scope,provider="iveri",environment="sandbox",mode="disabled",
                enabled=False,api_key_ciphertext=seal_credentials(creds,**scope)))
            db.flush()
            token = register_fixture(db,**scope,customer_id=customer.id,
                token=CardToken(str(uuid4()),"1234........5678","1229"))
            token_rows.append((token.id,token.version,token.ciphertext))
            consent = register_consent_fixture(db,**scope,customer_id=customer.id,
                public_token=token.public_token,reference="synthetic-mandate",evidence_sha256="a"*64,
                maximum_minor=1000,starts_on=day,ends_on=next_day,frequency="monthly")
            ids.append([plan_installment(db,**scope,customer_id=customer.id,consent_id=consent.id,
                        due_on=due,amount_minor=1000).id for due in (day,next_day)])
            db.add(IVeriPayfacProfile(application_id=app.id,master_application_id=initial.id,
                master_profile_version=1,sub_id=sub,name="Synthetic lender",city="Maseru",region="Maseru",
                postal_code="100",address="Synthetic",category_code="5311",
                settlement_reference=str(uuid4()),funding_reference=str(uuid4()),
                state="reviewed",proposed_by=proposer,reviewed_by=reviewer))
            db.flush()
            db.add(IVeriPayfacRecurringMapping(application_id=app.id,recurring_application_id=recurring.id,
                recurring_profile_version=1,proposed_by=proposer))
            db.flush()
        assert prepare_due(db,**scopes[0],today=day)["items"][0]["state"]=="blocked"
        assert db.get(CardInstallment,ids[0][0]).state=="planned"
        assert db.scalar(select(func.count()).select_from(CollectionDraft))==0
        assert db.scalar(select(func.count()).select_from(IVeriPayfacInstallmentRoute))==0
        with pytest.raises(ValueError):
            prepare_due(db,**{**scopes[0],"merchant_id":beta.id},today=day)
        for scope in scopes:
            db.get(IVeriPayfacRecurringMapping,scope["application_id"]).reviewed_by=reviewer
        db.flush()
        report = prepare_due(db,**scopes[0],today=day)
        result = report["items"][0]
        assert result["state"]=="reserved" and result["payfac_route"]["merchant_sub_id"]=="TEST-ALPHA"
        assert result["payfac_route"]["token_chain_verified"] is False
        assert all(result["payfac_route"][flag] is False for flag in (
            "provider_certified","execution_authorized","dispatch_enabled","posting_enabled","live_enabled"))
        batch = prepare_batch_run(db,**scopes[1],key="payfac-batch",today=day)
        assert batch["reserved_count"]==1 and batch["items"][0]["installment_id"]==ids[1][0]
        assert prepare_batch_run(db,**scopes[1],key="payfac-batch",today=day)==batch
        for scope, pair, sub in zip(scopes,ids,("TEST-ALPHA","TEST-BETA")):
            assert prepare_due(db,**scope,today=day)["items"]==[]
            route=db.get(IVeriPayfacInstallmentRoute,pair[0])
            assert route.application_id==scope["application_id"] and route.sub_id==sub
            assert route.initial_application_id==initial.id and route.recurring_application_id==recurring.id
            assert route.initial_profile_version==route.recurring_profile_version==1
            assert route.settlement_model=="provider_direct"
            assert route.draft_id==db.get(CardInstallment,pair[0]).draft_id
            assert route_payload(route)["execution_authorized"] is False
        from services.payfac_settlement import preview_installment_settlement
        from database.models.card_installment import CardInstallmentFeeSnapshot
        from database.models.iveri import IVeriAgreement
        from datetime import datetime, timezone
        agreement = IVeriAgreement(merchant_id=beta.id, version=1, status="approved",
            card_rate=Decimal("1"), recurring_rate=Decimal("1.5"), batch_rate=Decimal("2.5"),
            pos_rate=Decimal("0.75"), refund_fee=Decimal("5"), proposed_by=proposer,
            approved_by=reviewer, approved_at=datetime.now(timezone.utc))
        db.add(agreement)
        db.flush()
        # A blocked route must not leave a newly frozen fee.
        profile = db.get(IVeriPayfacProfile, apps[0].id)
        profile.state = "suspended"
        db.flush()
        with pytest.raises(ValueError):
            preview_installment_settlement(db, **scopes[0], installment_id=ids[0][0], provider_cost_minor=30)
        assert db.scalar(select(func.count()).select_from(CardInstallmentFeeSnapshot)) == 0
        profile.state = "reviewed"
        db.flush()
        previews = []
        for scope, pair, operation, commission in zip(scopes, ids, ("recurring","batch"), (10,25)):
            args = dict(**scope, installment_id=pair[0], provider_cost_minor=30)
            preview = preview_installment_settlement(db, **args)
            previews.append(preview)
            assert preview["operation"] == operation and preview["commission_minor"] == commission
            assert preview["company_settlement_reference"] == db.get(
                IVeriPayfacProfile, scope["application_id"]).settlement_reference
            assert preview["default_separate_invoice"]["company_bank_minor"] == 970
            assert preview["default_separate_invoice"]["illustrative_separate_commission_minor"] == commission
            assert preview["candidate_direct_split"]["company_bank_minor"] == 970-commission
            assert preview["candidate_direct_split"]["platform_bank_minor"] == commission
            assert preview["candidate_direct_split"]["illustrative_separate_commission_minor"] == 0
            assert not any(preview[k] for k in ("split_approved","invoice_authorized","posting_enabled",
                "bank_accounts_verified","execution_authorized","live_enabled"))
            assert preview_installment_settlement(db, **args) == preview
            with pytest.raises(ValueError):
                preview_installment_settlement(db, **{**args, "provider_cost_minor":31})
        assert previews[0]["company_settlement_reference"] != previews[1]["company_settlement_reference"]
        with pytest.raises(ValueError):
            preview_installment_settlement(db, **scopes[0], installment_id=ids[1][0], provider_cost_minor=30)
        assert db.scalar(select(func.count()).select_from(CardInstallmentFeeSnapshot)) == 2
        from services.payfac_commission import propose_destination, review_destination, suspend_destination
        from services.payfac_split_reconciliation import reconcile_split_fixture, get_split_evidence
        from database.models.iveri_payfac import IVeriPayfacSplitEvidence
        master_scope = dict(merchant_id=master.id,application_id=initial.id)
        commission_reference = str(uuid4())
        propose_destination(db,**master_scope,account_reference=commission_reference,actor_id=proposer)
        reports = []
        for scope, pair, preview in zip(scopes,ids,previews):
            report = dict(**scope,installment_id=pair[0],report_reference=str(uuid4()),
                company_reference=preview["company_settlement_reference"],commission_reference=commission_reference,
                merchant_sub_id=preview["merchant_sub_id"],gross_minor=1000,provider_cost_minor=30,
                company_bank_minor=preview["candidate_direct_split"]["company_bank_minor"],
                platform_bank_minor=preview["commission_minor"],actor_id=reviewer)
            reports.append(report)
            with pytest.raises(ValueError):
                reconcile_split_fixture(db,**report)
        assert db.scalar(select(func.count()).select_from(IVeriPayfacSplitEvidence)) == 0
        with pytest.raises(ValueError):
            review_destination(db,**master_scope,actor_id=proposer)
        review_destination(db,**master_scope,actor_id=reviewer)
        for report in reports:
            preview = preview_installment_settlement(db,merchant_id=report["merchant_id"],
                application_id=report["application_id"],installment_id=report["installment_id"],provider_cost_minor=30)
            assert preview["commission_account_reference"] == commission_reference
        for delta in ({"company_reference":reports[1]["company_reference"]},
                {"commission_reference":str(uuid4())},{"merchant_sub_id":"TEST-BETA"},
                {"company_bank_minor":950,"platform_bank_minor":20},
                {"provider_cost_minor":31,"company_bank_minor":959},
                {"gross_minor":1001}):
            with pytest.raises(ValueError):
                reconcile_split_fixture(db,**{**reports[0],**delta})
        first, created = reconcile_split_fixture(db,**reports[0])
        assert created and first["state"] == "synthetic_match"
        assert first["separate_commission_minor"] == 0
        assert not any(first[k] for k in ("settlement_verified","split_approved","invoice_authorized",
            "posting_enabled","execution_authorized"))
        assert reconcile_split_fixture(db,**reports[0]) == (first,False)
        with pytest.raises(ValueError):
            reconcile_split_fixture(db,**{**reports[0],"report_reference":str(uuid4())})
        with pytest.raises(ValueError):
            reconcile_split_fixture(db,**{**reports[1],"report_reference":reports[0]["report_reference"]})
        second, created = reconcile_split_fixture(db,**reports[1])
        assert created and second["platform_bank_minor"] == 25
        with pytest.raises(ValueError):
            get_split_evidence(db,**scopes[0],installment_id=ids[1][0])
        suspend_destination(db,**master_scope)
        with pytest.raises(ValueError):
            reconcile_split_fixture(db,**reports[0])
        assert preview_installment_settlement(db,**scopes[0],installment_id=ids[0][0],
            provider_cost_minor=30)["commission_account_reference"] is None
        assert get_split_evidence(db,**scopes[0],installment_id=ids[0][0]) == first
        assert db.scalar(select(func.count()).select_from(IVeriPayfacSplitEvidence)) == 2
        db.get(IVeriPayfacProfile,apps[0].id).state="suspended"
        db.flush()
        with pytest.raises(ValueError):
            preview_installment_settlement(db, **scopes[0], installment_id=ids[0][0], provider_cost_minor=30)
        assert prepare_due(db,**scopes[0],today=next_day)["items"][0]["state"]=="blocked"
        revoke_profile(db,merchant_id=master.id,application_id=recurring.id,environment="sandbox",expected_version=1)
        with pytest.raises(ValueError):
            preview_installment_settlement(db, **scopes[1], installment_id=ids[1][0], provider_cost_minor=30)
        assert prepare_due(db,**scopes[1],today=next_day)["items"][0]["state"]=="blocked"
        for pair in ids:
            assert db.get(CardInstallment,pair[1]).state=="planned"
            assert db.get(IVeriPayfacInstallmentRoute,pair[1]) is None
        for token_id,version,ciphertext in token_rows:
            token=db.get(PaymentToken,token_id)
            assert token.version==version and token.ciphertext==ciphertext
        assert db.scalar(select(func.count()).select_from(CollectionDraft))==2
        assert db.scalar(select(func.count()).select_from(IVeriPayfacInstallmentRoute))==2
        assert db.scalar(select(func.count()).select_from(PaymentIntent))==0
        assert db.scalar(select(func.count()).select_from(JournalEntry))==0
        db.commit()
    with Session(engine) as db:
        assert db.get(IVeriPayfacInstallmentRoute,ids[0][0]).sub_id=="TEST-ALPHA"
        assert db.get(IVeriPayfacInstallmentRoute,ids[1][0]).sub_id=="TEST-BETA"
        assert get_split_evidence(db,**scopes[0],installment_id=ids[0][0]) == first
        assert get_split_evidence(db,**scopes[1],installment_id=ids[1][0]) == second
    engine.dispose()
