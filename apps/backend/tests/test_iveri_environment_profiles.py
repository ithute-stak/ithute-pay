from types import SimpleNamespace
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine,select,func
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from database.base import Base
from database.config.config import settings
from database.models import Merchant,Application,AuditLog,ProviderConfiguration,GatewayProviderConfiguration,JournalEntry
from database.models.iveri import IVeriEnvironmentProfile
from database.session import get_db
from core.access_control import get_current_active_user
from routers.iveri_admin import router

def test_staged_profiles(monkeypatch):
    monkeypatch.setattr(settings,"DATA_ENCRYPTION_KEY","synthetic-test-encryption-key-only-12345")
    engine=create_engine("sqlite://",poolclass=StaticPool,connect_args={"check_same_thread":False})
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        m=Merchant(name="Fixture",slug="environment-profile")
        other=Merchant(name="Other",slug="environment-other")
        db.add_all([m,other]);db.flush()
        a=Application(merchant_id=m.id,name="Test",environment="test")
        b=Application(merchant_id=m.id,name="Live",environment="live")
        db.add_all([a,b]);db.commit()
        mid,aid,bid,oid=m.id,a.id,b.id,other.id
    api=FastAPI()
    api.include_router(router)
    def session():
        with Session(engine) as db:
            yield db
    actor=SimpleNamespace(id="synthetic-admin",role="platform_admin")
    api.dependency_overrides[get_db]=session
    api.dependency_overrides[get_current_active_user]=lambda:actor
    path=lambda app,env,merchant=mid:f"/admin/iveri/merchants/{merchant}/applications/{app}/environment-profiles/{env}"
    test=path(aid,"sandbox")
    live=path(bid,"production")
    data={"expected_version":0,"certificate_id":"11111111-1111-4111-8111-111111111111",
          "provider_application_id":"22222222-2222-4222-8222-222222222222",
          "authentication":"digest","digest_secret":"synthetic-private-secret","currency":"LSL",
          "products":["collections","recurring"],"max_amount_minor":100000,
          "callback_url":"https://merchant.example/notify","three_ds_return_url":"https://merchant.example/return",
          "reporting":{"user_group":"12345","username":"report-fixture","password":"report-secret",
                       "acquirer":"Nedbank","merchant_usn":"0012345"}}
    from providers.iveri import connectivity_probe
    calls=[]
    def fake_probe():
        calls.append("HEAD")
        return connectivity_probe.ProbeResult("https_reachable",405)
    monkeypatch.setattr(connectivity_probe,"tls_probe",fake_probe)
    probe_url=test+"/transport-probe"
    confirm={"confirm_transport_only":True}
    with TestClient(api) as client:
        actor.role="developer"
        assert client.get(live).status_code==403
        assert client.post(probe_url,json=confirm).status_code==403
        actor.role="platform_admin"
        assert client.post(path(aid,"production")+"/transport-probe",json=confirm).status_code==404
        assert client.post(path(aid,"sandbox",oid)+"/transport-probe",json=confirm).status_code==404
        assert client.post(probe_url,json={**confirm,"url":"https://private-sentinel.invalid"}).status_code==422
        assert client.post(probe_url,json={"confirm_transport_only":False}).status_code==422
        assert calls==[]
        # Reachability works before credentials are provisioned; not authentication.
        response=client.post(probe_url,json=confirm)
        assert response.status_code==200,response.text
        evidence=response.json()
        assert evidence["environment"]=="sandbox" and evidence["shared_gateway"] is True
        assert evidence["transport_reachable"] is True and evidence["http_status"]==405
        assert evidence["method"]=="HEAD" and evidence["endpoint"]=="https://portal.nedsecure.co.za/api/transactions"
        assert all(evidence[k] is False for k in ("authentication_verified","provider_certified","execution_authorized","dispatch_enabled","posting_enabled","live_enabled"))
        assert response.headers["cache-control"]=="no-store"
        assert client.post(live+"/transport-probe",json=confirm).status_code==429
        assert calls==["HEAD"]
        with Session(engine) as db:
            audit=db.get(AuditLog,evidence["audit_id"])
            assert audit.metadata_json["outcome"]=="https_reachable"
            assert audit.metadata_json["http_status"]==405
            assert audit.metadata_json["environment"]=="sandbox"
            assert db.scalar(select(func.count()).select_from(IVeriEnvironmentProfile))==0
            from datetime import timedelta
            audit.created_at-=timedelta(minutes=2)
            db.commit()
        monkeypatch.setattr(connectivity_probe,"tls_probe",lambda:connectivity_probe.ProbeResult("transport_unavailable"))
        failed=client.post(live+"/transport-probe",json=confirm)
        assert failed.status_code==200,failed.text
        assert failed.json()["transport_reachable"] is False and failed.json()["http_status"] is None
        assert failed.json()["environment"]=="production" and failed.json()["live_enabled"] is False
        # Fixed accounting fixture is separate from any bank or merchant ledger.
        from database.models import JournalLine,LedgerEntry,LedgerAccount
        accounting_url=test+"/accounting-rehearsal"
        actor.role="developer"
        assert client.get(accounting_url).status_code==403
        actor.role="platform_admin"
        assert client.get(live+"/accounting-rehearsal").status_code==409
        assert client.get(path(aid,"sandbox",oid)+"/accounting-rehearsal").status_code==404
        import httpx
        def blocked_network(*args,**kwargs):
            raise AssertionError("Accounting rehearsal must not access network")
        with monkeypatch.context() as patch:
            patch.setattr(httpx.HTTPTransport,"handle_request",blocked_network)
            accounting=client.get(accounting_url)
            assert accounting.status_code==200,accounting.text
            assert accounting.headers["cache-control"]=="no-store"
            assert accounting.json()==client.get(accounting_url).json()
        assert accounting.json()["total_debit_minor"]==accounting.json()["total_credit_minor"]==3700
        assert accounting.json()["merchant_balance_effect_minor"]==0
        assert accounting.json()["actual_recognized_revenue_minor"]==0
        assert accounting.json()["posting_enabled"] is False
        with Session(engine) as db:
            for model in (JournalEntry,JournalLine,LedgerEntry,LedgerAccount):
                assert db.scalar(select(func.count()).select_from(model))==0
        # Synthetic suite is available before acquirer credentials are provisioned.
        suite_url=test+"/transaction-suite"
        suite_request={"confirm_synthetic_only":True}
        actor.role="developer"
        assert client.post(suite_url,json=suite_request).status_code==403
        assert client.get(suite_url).status_code==403
        actor.role="platform_admin"
        assert client.post(live+"/transaction-suite",json=suite_request).status_code==409
        assert client.get(live+"/transaction-suite").status_code==409
        assert client.post(path(aid,"sandbox",oid)+"/transaction-suite",json=suite_request).status_code==404
        assert client.get(path(aid,"sandbox",oid)+"/transaction-suite").status_code==404
        assert client.post(suite_url,json={**suite_request,"pan":"private-sentinel"}).status_code==422
        assert client.post(suite_url,json={"confirm_synthetic_only":False}).status_code==422
        assert client.get(suite_url).json()["history"]==[]
        import httpx
        def no_real_transport(*args,**kwargs):
            raise AssertionError("Real HTTP transport forbidden during fixture test")
        with monkeypatch.context() as patch:
            patch.setattr(httpx.HTTPTransport,"handle_request",no_real_transport)
            suite=client.post(suite_url,json=suite_request)
        assert suite.status_code==200,suite.text
        report=suite.json()
        assert report["source"]=="offline_fixture" and report["fixture_amount_minor"]==2000
        assert report["passed"]==report["total"]==11
        assert all(row["passed"] for row in report["results"])
        assert all(report[k] is False for k in ("network_request_sent","provider_certified","execution_authorized","dispatch_enabled","posting_enabled","live_enabled"))
        assert suite.headers["cache-control"]=="no-store"
        assert all(secret not in suite.text for secret in ("synthetic-rehearsal-secret","1234........5678","synthetic-suite-reference"))
        history=client.get(suite_url).json()
        assert len(history["history"])==1
        assert history["history"][0]["audit_id"]==report["audit_id"]
        assert history["history"][0]["passed"]==11
        with Session(engine) as db:
            audit=db.get(AuditLog,report["audit_id"])
            assert audit.metadata_json["source"]=="offline_fixture"
            assert audit.metadata_json["network_request_sent"] is False
            for model in (IVeriEnvironmentProfile,ProviderConfiguration,GatewayProviderConfiguration,JournalEntry):
                assert db.scalar(select(func.count()).select_from(model))==0
        # Operations snapshots are read-only and distinct by environment.
        from database.models.iveri import IVeriTransactionDraft, IVeriNotificationReceipt
        operations=test+"/operations"
        actor.role="developer"
        assert client.get(operations).status_code==403
        actor.role="platform_admin"
        assert client.get(path(aid,"sandbox",oid)+"/operations").status_code==404
        assert client.get(path(aid,"production")+"/operations").status_code==404
        with Session(engine) as db:
            # A draft belonging to another internal application cannot enter the test totals.
            another=Application(merchant_id=mid,name="Another test",environment="test")
            db.add(another);db.flush()
            own=IVeriTransactionDraft(application_id=aid,idempotency_key="monitor-own",
                reference="private-monitor-reference",amount_minor=2000,currency="LSL",state="draft")
            other_draft=IVeriTransactionDraft(application_id=another.id,idempotency_key="monitor-other",
                reference="private-other-reference",amount_minor=3000,currency="LSL",state="review")
            db.add_all([own,other_draft]);db.flush()
            db.add(IVeriNotificationReceipt(draft_id=own.id,
                provider_identity="private-monitor-identity",fingerprint="a"*64,
                outcome="unverified_success",conflict_count=1))
            db.commit()
        ops=client.get(operations)
        assert ops.status_code==200,ops.text
        assert ops.headers["cache-control"]=="no-store"
        report=ops.json()
        assert report["environment"]=="sandbox" and report["profile_state"]=="not_configured"
        assert report["latest_transport"]["http_status"]==405
        assert report["latest_suite"]["passed"]==11
        assert report["offline_counts"]["drafts"]=={"draft":1,"review":0,"cancelled":0}
        assert report["offline_counts"]["notification_receipts"]=={"unverified_success":1,"unverified_review":0}
        assert report["offline_counts"]["receipts_with_conflicts"]==1
        assert all(report[k] is False for k in ("live_metrics_available","isolated_queue_metrics_available",
            "loan_balance_metrics_available","provider_certified","authentication_verified","dispatch_enabled",
            "posting_enabled","live_enabled"))
        assert "private-monitor" not in ops.text and "private-other" not in ops.text
        production=client.get(live+"/operations")
        assert production.status_code==200,production.text
        assert production.json()["offline_counts"] is None and production.json()["latest_suite"] is None
        assert production.json()["latest_transport"]["outcome"]=="transport_unavailable"
        assert production.json()["release_decision"]=="no_go"
        assert calls==["HEAD"]
        initial=client.get(test).json()
        assert initial["state"]=="not_configured"
        assert initial["local_checks"]["dedicated_encryption_key"]=="pass"
        assert initial["local_checks"]["staged_profile"]=="blocked"
        assert initial["local_checks"]["scope_bound_envelope"]=="blocked"
        assert initial["local_checks"]["requested_products"]=="not_configured"
        assert initial["activation_decision"]=="no_go"
        assert all(value=="unverified" for value in initial["external_checks"].values())
        assert client.put(path(aid,"production"),json=data).status_code==404
        assert client.put(path(aid,"sandbox",oid),json=data).status_code==404
        assert client.put(test,json={**data,"live_enabled":True}).status_code==422
        assert client.put(test,json={**data,"callback_url":"http://merchant.example"}).status_code==422
        r=client.put(test,json=data)
        assert r.status_code==200,r.text
        assert r.json()["version"]==1 and r.json()["configuration_valid"]
        assessment=r.json()
        assert assessment["assessment_schema"]==1
        assert len(assessment["local_checks"])==9
        assert all(v=="pass" for v in assessment["local_checks"].values())
        assert len(assessment["external_checks"])==9
        assert all(v=="unverified" for v in assessment["external_checks"].values())
        assert assessment["activation_decision"]=="no_go"
        assert assessment["authentication_verified"] is False and assessment["network_verified"] is False
        assert r.headers["cache-control"]=="no-store"
        for secret in (data["certificate_id"],data["provider_application_id"],data["digest_secret"],"report-secret","report-fixture"):
            assert secret not in r.text and secret not in client.get(test).text
        rehearsal_url=test+"/authentication-rehearsal"
        request={"expected_version":1,"confirm_offline_only":True}
        def no_network(*args,**kwargs):
            raise AssertionError("Offline rehearsal attempted network I/O")
        monkeypatch.setattr(connectivity_probe,"_client",no_network)
        actor.role="developer"
        assert client.post(rehearsal_url,json=request).status_code==403
        actor.role="platform_admin"
        assert client.post(rehearsal_url,json={**request,"expected_version":2}).status_code==409
        assert client.post(rehearsal_url,json={**request,"command":"Debit"}).status_code==422
        assert client.post(rehearsal_url,json={**request,"confirm_offline_only":False}).status_code==422
        rehearsal=client.post(rehearsal_url,json=request)
        assert rehearsal.status_code==200,rehearsal.text
        report=rehearsal.json()
        assert report["profile_version"]==1 and report["authentication"]=="digest"
        assert report["mode"]=="Test" and report["command"]=="TransactionStatus"
        assert report["digest_signing"]=="passed_locally"
        assert report["provider_authentication"]=="unverified"
        assert all(report[k] is False for k in ("network_request_sent","authentication_verified","provider_certified","execution_authorized","dispatch_enabled","posting_enabled","live_enabled"))
        assert rehearsal.headers["cache-control"]=="no-store"
        for secret in (data["certificate_id"],data["provider_application_id"],data["digest_secret"],"report-secret"):
            assert secret not in rehearsal.text
        assert "offline-rehearsal-" not in rehearsal.text and "body" not in report and "digest" not in report
        with Session(engine) as db:
            log=db.get(AuditLog,report["audit_id"])
            assert log.metadata_json["profile_version"]==1
            assert log.metadata_json["network_request_sent"] is False
            assert data["digest_secret"] not in str(log.metadata_json)
        assert client.put(test,json=data).status_code==409
        assert client.put(live,json=data).status_code==409
        production={**data,"provider_application_id":"33333333-3333-4333-8333-333333333333",
            "authentication":"legacy","digest_secret":None}
        r=client.put(live,json=production)
        assert r.status_code==200,r.text
        assert r.json()["provider_mode"]=="Live" and r.json()["state"]=="staged"
        assert all(r.json()[k] is False for k in ("provider_certified","dispatch_enabled","posting_enabled","live_enabled"))
        assert client.post(live+"/revoke",json={"expected_version":1}).json()["version"]==2
        assert client.put(live,json=production).status_code==409
        assert client.put(live,json={**production,"expected_version":2}).json()["version"]==3
        assert client.get(test).json()["version"]==1
        assert client.post(live+"/authentication-rehearsal",json={**request,"expected_version":3}).status_code==409
        enquiry_url=test+"/gateway-enquiry"
        enquiry_request={"expected_version":1,"reference":"fixture-approved-reference",
            "confirm_acquirer_test_application":True,"confirm_legacy_authentication":True,
            "confirm_readonly_only":True}
        gateway_calls=[]
        def fake_enquiry(cfg,**kwargs):
            gateway_calls.append((cfg.test_application_id,kwargs))
            return connectivity_probe.ProbeResult("correlated_test_response",200,"0")
        monkeypatch.setattr(connectivity_probe,"legacy_test_enquiry",fake_enquiry)
        monkeypatch.setattr(settings,"IVERI_SANDBOX_READONLY_ENABLED",False)
        assert client.post(enquiry_url,json=enquiry_request).status_code==409
        monkeypatch.setattr(settings,"IVERI_SANDBOX_READONLY_ENABLED",True)
        assert client.post(enquiry_url,json=enquiry_request).status_code==409 # digest never falls back
        assert client.post(live+"/gateway-enquiry",json={**enquiry_request,"expected_version":3}).status_code==409
        assert client.post(path(aid,"sandbox",oid)+"/gateway-enquiry",json=enquiry_request).status_code==404
        actor.role="developer"
        assert client.post(enquiry_url,json=enquiry_request).status_code==403
        actor.role="platform_admin"
        assert client.post(enquiry_url,json={**enquiry_request,"command":"Debit"}).status_code==422
        assert client.post(enquiry_url,json={**enquiry_request,"confirm_acquirer_test_application":False}).status_code==422
        assert not gateway_calls
        from providers.iveri import tokenization
        from providers.iveri.cards import CardToken
        from datetime import date
        token_url=test+"/tokenization-test"
        token_request={"expected_version":1,"expiry":date.today().strftime("%m%y"),
            "confirm_acquirer_test_application":True,"confirm_legacy_authentication":True,
            "confirm_acquirer_test_instrument":True}
        token_calls=[]
        token_id="55555555-5555-4555-8555-555555555555"
        request_id="66666666-6666-4666-8666-666666666666"
        def fake_tokenization(cfg,**kwargs):
            token_calls.append((cfg.test_application_id,kwargs))
            with Session(engine) as verification:
                started=verification.scalar(select(AuditLog).where(
                    AuditLog.merchant_id==mid,AuditLog.action=="iveri.sandbox_tokenization.attempt").order_by(AuditLog.created_at.desc()).limit(1))
                assert started.metadata_json["outcome"]=="started"
            return tokenization.TokenizationEvidence("reported_test_token",200,"0",
                CardToken(token_id,tokenization._TEST_MASK,kwargs["expiry"]),request_id,tokenization.config_binding(cfg))
        monkeypatch.setattr(tokenization,"tokenize_approved_test_fixture",fake_tokenization)
        monkeypatch.setattr(settings,"IVERI_SANDBOX_TOKENIZATION_ENABLED",False)
        assert client.get(test).json()["sandbox_tokenization_enabled"] is False
        assert client.post(token_url,json=token_request).status_code==409
        monkeypatch.setattr(settings,"IVERI_SANDBOX_TOKENIZATION_ENABLED",True)
        assert client.get(test).json()["sandbox_tokenization_enabled"] is True
        assert client.get(live).json()["sandbox_tokenization_enabled"] is False
        assert client.post(token_url,json=token_request).status_code==409
        assert client.post(live+"/tokenization-test",json={**token_request,"expected_version":3}).status_code==409
        assert client.post(path(aid,"sandbox",oid)+"/tokenization-test",json=token_request).status_code==404
        actor.role="developer"
        assert client.post(token_url,json=token_request).status_code==403
        actor.role="platform_admin"
        assert client.post(token_url,json={**token_request,"pan":"private-sentinel"}).status_code==422
        assert client.post(token_url,json={**token_request,"confirm_acquirer_test_instrument":False}).status_code==422
        assert not token_calls
        legacy={**data,"expected_version":1,"authentication":"legacy","digest_secret":None}
        assert client.put(test,json=legacy).status_code==200
        assert client.post(token_url,json=token_request).status_code==409
        # Fixed certification Debit is distinct from tokenization, uses an
        # explicit gate and leaves a durable claim before any external call.
        from providers.iveri import sandbox_debit_test
        debit_url=test+"/debit-certification-test"
        debit_input={"expected_version":2,"expiry":token_request["expiry"],
            "confirm_test_application":True,"confirm_legacy_authentication":True,
            "confirm_test_instrument":True,"confirm_lsl_test_debit":True}
        debit_calls=[]
        def fake_debit(cfg,**kwargs):
            debit_calls.append(kwargs)
            with Session(engine) as verify:
                claim=verify.scalar(select(AuditLog).where(AuditLog.merchant_id==mid,
                    AuditLog.action=="iveri.sandbox_debit_certification.attempt"))
                assert claim.metadata_json["outcome"]=="started"
                assert claim.metadata_json["reference"]==kwargs["reference"]
                assert claim.metadata_json["trace"]==kwargs["trace"]
            return sandbox_debit_test.TestDebitEvidence("reported_test_approval",200,"0")
        monkeypatch.setattr(sandbox_debit_test,"execute_confirmed_test",fake_debit)
        monkeypatch.setattr(settings,"IVERI_SANDBOX_DEBIT_TEST_ENABLED",False)
        assert client.get(debit_url).json()["attempt"] is None
        assert client.post(debit_url,json=debit_input).status_code==409
        monkeypatch.setattr(settings,"IVERI_SANDBOX_DEBIT_TEST_ENABLED",True)
        actor.role="developer"
        assert client.post(debit_url,json=debit_input).status_code==403
        actor.role="platform_admin"
        assert client.post(live+"/debit-certification-test",json=debit_input).status_code==409
        assert client.post(path(aid,"sandbox",oid)+"/debit-certification-test",json=debit_input).status_code==404
        assert client.post(debit_url,json={**debit_input,"expected_version":1}).status_code==409
        for invalid in ({"amount_minor":200},{"pan":"private-fixture"},{"confirm_lsl_test_debit":False}):
            assert client.post(debit_url,json={**debit_input,**invalid}).status_code==422
        assert not debit_calls
        debit_response=client.post(debit_url,json=debit_input)
        assert debit_response.status_code==200,debit_response.text
        debit_report=debit_response.json()
        assert debit_report["outcome"]=="reported_test_approval" and debit_report["amount_minor"]==100
        assert all(debit_report[k] is False for k in ("payment_verified","provider_certified",
            "execution_authorized","retry_authorized","posting_enabled","live_enabled"))
        assert debit_response.headers["cache-control"]=="no-store"
        assert client.get(debit_url).json()["attempt"]==debit_report
        assert client.post(debit_url,json=debit_input).status_code==409
        assert len(debit_calls)==1
        with Session(engine) as db:
            debit_claim=db.get(AuditLog,debit_report["audit_id"])
            assert debit_claim.metadata_json["outcome"]=="reported_test_approval"
            assert len(debit_claim.metadata_json["packet_sha256"])==64
            assert data["certificate_id"] not in str(debit_claim.metadata_json)
            assert tokenization._TEST_PAN not in str(debit_claim.metadata_json)
            # Simulate an interrupted observation: even the started state is
            # visible for reconciliation and cannot be sent again.
            debit_claim.metadata_json={**debit_claim.metadata_json,"outcome":"started"}
            db.commit()
        assert client.get(debit_url).json()["attempt"]["outcome"]=="started"
        assert client.post(debit_url,json=debit_input).status_code==409
        assert len(debit_calls)==1
        # Status is a separate read-only observation of the original attempt,
        # never a replacement for its durable audit record.
        from datetime import timedelta
        from providers.iveri import certification_status
        from uuid import uuid4
        status_url=debit_url+"/status"
        status_input={"expected_version":2,"debit_audit_id":debit_report["audit_id"],
            "confirm_test_application":True,"confirm_legacy_authentication":True,"confirm_readonly_only":True}
        status_calls=[]
        def fake_status(cfg,**kwargs):
            status_calls.append(kwargs)
            with Session(engine) as verify:
                record=verify.scalar(select(AuditLog).where(AuditLog.action=="iveri.sandbox_debit_certification.status",
                    AuditLog.merchant_id==mid).order_by(AuditLog.created_at.desc()).limit(1))
                assert record.metadata_json["outcome"]=="started"
                assert record.metadata_json["debit_audit_id"]==debit_report["audit_id"]
            return certification_status.CertificationStatusEvidence("reported_test_approval",200,"0")
        monkeypatch.setattr(certification_status,"observe_confirmed_test",fake_status)
        monkeypatch.setattr(settings,"IVERI_SANDBOX_READONLY_ENABLED",False)
        assert client.get(status_url).json()["observations"]==[]
        assert client.post(status_url,json=status_input).status_code==409
        monkeypatch.setattr(settings,"IVERI_SANDBOX_READONLY_ENABLED",True)
        actor.role="developer"
        assert client.post(status_url,json=status_input).status_code==403
        actor.role="platform_admin"
        assert client.post(live+"/debit-certification-test/status",json=status_input).status_code==409
        assert client.post(status_url,json={**status_input,"expected_version":1}).status_code==409
        assert client.post(status_url,json={**status_input,"debit_audit_id":str(uuid4())}).status_code==409
        assert client.post(status_url,json={**status_input,"reference":"arbitrary"}).status_code==422
        assert client.post(status_url,json={**status_input,"confirm_readonly_only":False}).status_code==422
        assert client.post(status_url,json=status_input).status_code==409
        assert not status_calls
        with Session(engine) as db:
            claim=db.get(AuditLog,debit_report["audit_id"])
            claim.created_at-=timedelta(minutes=2)
            db.commit()
        observed=client.post(status_url,json=status_input)
        assert observed.status_code==200,observed.text
        status_report=observed.json()
        assert status_report["outcome"]=="reported_test_approval"
        assert status_report["comparison"]=="previous_outcome_uncertain"
        assert all(status_report[k] is False for k in ("payment_verified","provider_certified",
            "execution_authorized","retry_authorized","posting_enabled","live_enabled"))
        assert observed.headers["cache-control"]=="no-store"
        assert status_calls[0]["reference"]==debit_report["reference"]
        assert status_calls[0]["trace"]==debit_report["trace"]
        assert client.get(status_url).json()["observations"]==[status_report]
        assert client.post(status_url,json=status_input).status_code==409
        assert client.get(debit_url).json()["attempt"]["outcome"]=="started"
        assert client.post(debit_url,json=debit_input).status_code==409
        with Session(engine) as db:
            row=db.get(AuditLog,status_report["audit_id"])
            row.created_at-=timedelta(minutes=2)
            row.metadata_json={**row.metadata_json,"outcome":"started"}
            db.commit()
        assert client.post(status_url,json=status_input).status_code==409
        assert len(status_calls)==len(debit_calls)==1
        monkeypatch.setattr(settings,"IVERI_SANDBOX_READONLY_ENABLED",False)
        monkeypatch.setattr(settings,"IVERI_SANDBOX_DEBIT_TEST_ENABLED",False)
        token_request["expected_version"]=2
        response=client.post(token_url,json=token_request)
        assert response.status_code==200,response.text
        result=response.json()
        assert result["token_reported"] is True and result["token_retained"] is False
        assert result["provider_code"]=="0"
        assert all(result[k] is False for k in ("authentication_verified","provider_certified",
            "payment_authorized","execution_authorized","dispatch_enabled","posting_enabled","live_enabled"))
        assert response.headers["cache-control"]=="no-store"
        assert len(token_calls)==1
        assert token_calls[0][0]==data["provider_application_id"]
        assert client.post(token_url,json=token_request).status_code==429
        for secret in (token_id,request_id,tokenization._TEST_PAN,tokenization._TEST_MASK,data["certificate_id"]):
            assert secret not in response.text
        with Session(engine) as db:
            audit=db.get(AuditLog,result["audit_id"])
            assert audit.metadata_json["outcome"]=="reported_test_token"
            assert audit.metadata_json["provider_code"]=="0"
            assert audit.metadata_json["token_retained"] is False
            assert all(secret not in str(audit.metadata_json) for secret in (token_id,request_id,tokenization._TEST_PAN))
            from datetime import timedelta
            audit.created_at-=timedelta(minutes=2)
            db.commit()
        vault_url=test+"/sandbox-tokens"
        assert client.get(vault_url).json()["tokens"]==[]
        assert client.get(live+"/sandbox-tokens").status_code==409
        assert client.get(path(aid,"sandbox",oid)+"/sandbox-tokens").status_code==404
        retained=client.post(token_url,json={**token_request,"retain_test_token":True})
        assert retained.status_code==200,retained.text
        record=retained.json()
        assert record["token_retained"] is True and record["retention_status"]=="retained"
        stored_id=record["retained_token_id"]
        assert len(token_calls)==2
        from database.models import PaymentToken
        with Session(engine) as db:
            stored=db.get(PaymentToken,stored_id)
            assert stored.state=="sandbox_test"
            assert all(secret not in stored.ciphertext for secret in (token_id,request_id,tokenization._TEST_MASK))
            assert stored.public_token not in retained.text
        assert client.get(vault_url).json()["tokens"]==[{"id":stored_id,"state":"sandbox_test","version":0,"payment_enabled":False}]
        # Operator mandate drafts use the local business date and a server-generated
        # synthetic terms digest. No customer consent claim or payment is possible.
        from routers.iveri_admin import _mandate_today
        from database.models import CardConsent,CardInstallment
        mandates_url=test+"/sandbox-mandates"
        day=_mandate_today().isoformat()
        mandate_request={"token_id":stored_id,"expected_profile_version":2,
            "expected_token_version":0,"reference":"test-once-operator","maximum_minor":5000,
            "starts_on":day,"ends_on":day,"frequency":"once","confirm_synthetic_only":True}
        assert client.get(mandates_url).json()["mandates"]==[]
        assert client.get(live+"/sandbox-mandates").status_code==409
        assert client.get(path(aid,"sandbox",oid)+"/sandbox-mandates").status_code==404
        actor.role="developer"
        assert client.get(mandates_url).status_code==403
        assert client.post(mandates_url,json=mandate_request).status_code==403
        actor.role="platform_admin"
        assert client.post(mandates_url,json={**mandate_request,"confirm_synthetic_only":False}).status_code==422
        assert client.post(mandates_url,json={**mandate_request,"pan":"not-allowed"}).status_code==422
        assert client.post(mandates_url,json={**mandate_request,"expected_profile_version":1}).status_code==409
        assert client.post(mandates_url,json={**mandate_request,"maximum_minor":100001}).status_code==422
        assert client.post(mandates_url,json={**mandate_request,"starts_on":"2026-02-30"}).status_code==409
        created=client.post(mandates_url,json=mandate_request)
        assert created.status_code==200,created.text
        mandate=created.json()
        assert created.headers["cache-control"]=="no-store"
        assert mandate["state"]=="sandbox_test" and mandate["token_id"]==stored_id
        assert all(mandate[k] is False for k in ("consent_verified","provider_certified",
            "payment_enabled","dispatch_enabled","posting_enabled"))
        assert client.post(mandates_url,json=mandate_request).json()==mandate
        assert client.post(mandates_url,json={**mandate_request,"maximum_minor":5001}).status_code==409
        assert client.get(mandates_url).json()["mandates"]==[mandate]
        assert all(s not in created.text for s in (token_id,request_id,tokenization._TEST_MASK))
        assessment_url=mandates_url+"/"+mandate["id"]+"/assess"
        assess={"expected_profile_version":2,"expected_mandate_version":0,"amount_minor":5000,"due_on":day}
        assessment=client.post(assessment_url,json=assess)
        assert assessment.status_code==200,assessment.text
        assessed=assessment.json()
        assert assessed["local_terms_match"] is True
        assert all(assessed[k] is False for k in ("consent_verified","payment_enabled","schedule_verified",
            "execution_authorized","retry_authorized","balance_verified"))
        assert client.post(assessment_url,json={**assess,"amount_minor":5001}).status_code==409
        assert client.post(assessment_url,json={**assess,"expected_mandate_version":1}).status_code==409
        assert client.post(assessment_url,json={**assess,"due_on":"2000-01-01"}).status_code==409
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(CardConsent))==1
            assert db.scalar(select(func.count()).select_from(CardInstallment))==0
            assert db.scalar(select(func.count()).select_from(JournalEntry))==0
        # Non-financial installment lifecycle over the same retained test mandate.
        schedule_url=mandates_url+"/"+mandate["id"]+"/installments"
        schedule_request={"expected_profile_version":2,"expected_mandate_version":0,
            "amount_minor":5000,"confirm_synthetic_only":True}
        assert client.get(schedule_url).json()["installments"]==[]
        assert client.get(schedule_url.replace(test,live,1)).status_code==409
        assert client.get(schedule_url.replace(test,path(aid,"sandbox",oid),1)).status_code==404
        actor.role="developer"
        assert client.get(schedule_url).status_code==403
        assert client.post(schedule_url,json=schedule_request).status_code==403
        actor.role="platform_admin"
        assert client.post(schedule_url,json={**schedule_request,"amount_minor":5001}).status_code==409
        assert client.post(schedule_url,json={**schedule_request,"confirm_synthetic_only":False}).status_code==422
        assert client.post(schedule_url,json={**schedule_request,"expected_mandate_version":1}).status_code==409
        planned=client.post(schedule_url,json=schedule_request)
        assert planned.status_code==200,planned.text
        plan=planned.json()
        assert planned.headers["cache-control"]=="no-store"
        assert len(plan["installments"])==1
        item=plan["installments"][0]
        assert item["state"]=="sandbox_planned" and item["due_on"]==day and item["amount_minor"]==5000
        assert client.post(schedule_url,json=schedule_request).json()==plan
        assert client.post(schedule_url,json={**schedule_request,"amount_minor":4999}).status_code==409
        hold_url=schedule_url+"/"+item["id"]+"/hold"
        cancel_url=schedule_url+"/"+item["id"]+"/cancel"
        hold={"expected_profile_version":2,"expected_mandate_version":0,"expected_version":0,"confirm_local_hold_only":True}
        actor.role="developer"
        assert client.post(hold_url,json=hold).status_code==403
        assert client.post(cancel_url,json={"expected_version":0}).status_code==403
        actor.role="platform_admin"
        assert client.post(hold_url,json={**hold,"expected_version":1}).status_code==409
        assert client.post(hold_url,json={**hold,"confirm_local_hold_only":False}).status_code==422
        preview_url=schedule_url+"/"+item["id"]+"/repayment-preview"
        preview={"expected_profile_version":2,"expected_mandate_version":0,"expected_version":0,
            "outstanding_minor":3500,"requested_minor":5000,"assume_partial_permission":False,
            "confirm_synthetic_only":True}
        actor.role="developer"
        assert client.post(preview_url,json=preview).status_code==403
        actor.role="platform_admin"
        assert client.post(preview_url.replace(test,live,1),json=preview).status_code==409
        assert client.post(preview_url.replace(test,path(aid,"sandbox",oid),1),json=preview).status_code==404
        for change in ({"expected_profile_version":1},{"expected_mandate_version":1},{"expected_version":1}):
            assert client.post(preview_url,json={**preview,**change}).status_code==409
        for change in ({"requested_minor":0},{"outstanding_minor":-1},{"outstanding_minor":True},
                       {"assume_partial_permission":"true"},{"confirm_synthetic_only":False},
                       {"bank_balance_minor":3500}):
            assert client.post(preview_url,json={**preview,**change}).status_code==422
        blocked=client.post(preview_url,json=preview)
        assert blocked.status_code==200,blocked.text
        assert blocked.json()["outcome"]=="amount_change_requires_permission"
        assert blocked.json()["proposed_minor"]==0
        permitted=client.post(preview_url,json={**preview,"assume_partial_permission":True})
        assert permitted.status_code==200,permitted.text
        assert permitted.headers["cache-control"]=="no-store"
        result=permitted.json()
        assert result["outcome"]=="amount_prepared" and result["proposed_minor"]==3500
        assert result["hypothetical_remaining_minor"]==0 and result["effective_limit_minor"]==5000
        assert result["source"]=="hypothetical_lender_amount"
        assert all(result[k] is False for k in ("debt_verified","partial_permission_verified",
            "reservation_created","consent_verified","balance_verified","execution_authorized",
            "dispatch_enabled","posting_enabled","retry_authorized"))
        full=client.post(preview_url,json={**preview,"outstanding_minor":7000}).json()
        assert full["proposed_minor"]==5000 and full["hypothetical_remaining_minor"]==2000
        assert client.post(preview_url,json={**preview,"outstanding_minor":0}).json()["outcome"]=="nothing_due"
        assert client.get(schedule_url).json()["installments"]==[item]
        # A stored assertion must identify the same customer and actual local
        # installment, current business day, latest revision and exact fingerprint.
        from uuid import uuid4
        from datetime import date,timedelta
        from database.models import ApiKey,CollectionDraft
        from database.models.collection import LenderRepaymentSnapshot,LoanRepaymentHold
        from database.schemas.collections import LenderSnapshotInput
        from services.lender_repayment_snapshots import submit_snapshot
        from services.security_service import sha256_text
        from services.payment_customers import register_customer
        stored_url=schedule_url+"/"+item["id"]+"/stored-repayment-preview"
        loan=str(uuid4())
        business_day=date.fromisoformat(day)
        scope=dict(merchant_id=mid,application_id=aid)
        with Session(engine) as db:
            secret="ipb_test_"+"q"*40
            key=ApiKey(application_id=aid,prefix=secret[:16],secret_hash=sha256_text(secret),
                last4=secret[-4:],scopes=["payments:collections:test"])
            db.add(key);db.flush()
            key_id=key.id
            customer_id=db.get(PaymentToken,stored_id).customer_id
            other_customer=register_customer(db,**scope,key="stored-preview-other",external_reference="stored-preview-other")
            other_customer_id=other_customer.id
            db.commit()
        statement=dict(customer_id=customer_id,loan_reference=loan,installment_reference=item["id"],
            version=1,as_of=day,due_on=day,outstanding_minor=7000,
            installment_remaining_minor=3500,currency="LSL",confirm_synthetic_only=True)
        def record_statement(data,when=business_day):
            with Session(engine) as db:
                result=submit_snapshot(db,**scope,key_id=key_id,data=LenderSnapshotInput(**data),today=when)
                db.commit()
                return result
        evidence=record_statement(statement)
        stored_request={k:v for k,v in preview.items() if k!="outstanding_minor"}
        stored_request.update(loan_reference=loan,expected_snapshot_version=1,
            expected_snapshot_fingerprint=evidence["fingerprint"])
        actor.role="developer"
        assert client.post(stored_url,json=stored_request).status_code==403
        actor.role="platform_admin"
        assert client.post(stored_url.replace(test,live,1),json=stored_request).status_code==409
        assert client.post(stored_url.replace(test,path(aid,"sandbox",oid),1),json=stored_request).status_code==404
        for changes in ({"expected_snapshot_fingerprint":"0"*64},{"expected_snapshot_version":2},
                {"expected_version":1},{"expected_profile_version":1},{"loan_reference":str(uuid4())}):
            assert client.post(stored_url,json={**stored_request,**changes}).status_code==409
        for changes in ({"outstanding_minor":99999},{"expected_snapshot_version":True},
                {"expected_snapshot_fingerprint":"invalid"},{"assume_partial_permission":"true"},
                {"confirm_synthetic_only":False}):
            assert client.post(stored_url,json={**stored_request,**changes}).status_code==422
        response=client.post(stored_url,json=stored_request)
        assert response.status_code==200,response.text
        assert response.json()["outcome"]=="amount_change_requires_permission"
        assert response.json()["proposed_minor"]==0
        permitted_request={**stored_request,"assume_partial_permission":True}
        response=client.post(stored_url,json=permitted_request)
        assert response.status_code==200,response.text
        result=response.json()
        assert result["source"]=="authenticated_test_application_assertion"
        assert result["snapshot_id"]==evidence["id"] and result["snapshot_fingerprint"]==evidence["fingerprint"]
        assert result["snapshot_version"]==1 and result["outstanding_minor"]==7000
        assert result["installment_remaining_minor"]==3500 and result["proposed_minor"]==3500
        assert result["hypothetical_remaining_minor"]==3500
        assert all(result[k] is False for k in ("debt_verified","partial_permission_verified",
            "reservation_created","consent_verified","balance_verified","execution_authorized",
            "dispatch_enabled","posting_enabled","retry_authorized"))
        assert response.headers["cache-control"]=="no-store"
        for changes,when in (({"customer_id":other_customer_id},business_day),
                ({"installment_reference":str(uuid4())},business_day),
                ({"due_on":"2000-01-01"},business_day),
                ({"as_of":(business_day-timedelta(days=1)).isoformat()},business_day-timedelta(days=1))):
            bad=record_statement({**statement,"loan_reference":str(uuid4()),**changes},when)
            assert client.post(stored_url,json={**permitted_request,"loan_reference":bad["loan_reference"],
                "expected_snapshot_fingerprint":bad["fingerprint"]}).status_code==409
        # Evidence-bound planning cannot accept an operator's partial-payment
        # assumption. Record one explicit immutable synthetic policy.
        authorization_url=mandates_url+"/"+mandate["id"]+"/authorization-evidence"
        evidence_preview_url=schedule_url+"/"+item["id"]+"/evidence-bound-preview"
        authorization_input={"expected_profile_version":2,"expected_mandate_version":0,
            "partial_amount_allowed":True,"confirm_synthetic_only":True}
        bound_input={k:v for k,v in stored_request.items() if k!="assume_partial_permission"}
        bound_input["expected_terms_sha256"]="0"*64
        assert client.get(authorization_url).status_code==404
        assert client.post(evidence_preview_url,json=bound_input).status_code==409
        actor.role="developer"
        assert client.post(authorization_url,json=authorization_input).status_code==403
        assert client.get(authorization_url).status_code==403
        assert client.post(evidence_preview_url,json=bound_input).status_code==403
        actor.role="platform_admin"
        assert client.post(authorization_url.replace(test,live,1),json=authorization_input).status_code==409
        assert client.post(authorization_url.replace(test,path(aid,"sandbox",oid),1),
            json=authorization_input).status_code==404
        for invalid in ({"partial_amount_allowed":"true"},{"confirm_synthetic_only":False},
                        {"consent_verified":True}):
            assert client.post(authorization_url,json={**authorization_input,**invalid}).status_code==422
        assert client.post(authorization_url,json={**authorization_input,"expected_mandate_version":1}).status_code==409
        authorization_response=client.post(authorization_url,json=authorization_input)
        assert authorization_response.status_code==200,authorization_response.text
        authorization=authorization_response.json()
        assert authorization["state"]=="recorded_synthetic"
        assert authorization["partial_amount_allowed"] is True
        assert authorization["maximum_minor"]==5000
        assert all(authorization[k] is False for k in ("consent_verified","provider_certified",
            "execution_authorized","dispatch_enabled","posting_enabled"))
        assert client.get(authorization_url).json()==authorization
        assert client.post(authorization_url,json=authorization_input).json()==authorization
        assert client.post(authorization_url,json={**authorization_input,"partial_amount_allowed":False}).status_code==409
        assert client.post(evidence_preview_url,json=bound_input).status_code==409
        bound_input["expected_terms_sha256"]=authorization["terms_sha256"]
        assert client.post(evidence_preview_url,json={**bound_input,"assume_partial_permission":True}).status_code==422
        assert client.post(evidence_preview_url,json={**bound_input,"expected_profile_version":1}).status_code==409
        bound_response=client.post(evidence_preview_url,json=bound_input)
        assert bound_response.status_code==200,bound_response.text
        bound_result=bound_response.json()
        assert bound_result["proposed_minor"]==3500 and bound_result["recorded_partial_permission"] is True
        assert bound_result["authorization_terms_sha256"]==authorization["terms_sha256"]
        assert bound_result["authorization_source"]=="recorded_synthetic_terms"
        assert "assumed_partial_permission" not in bound_result
        assert all(bound_result[k] is False for k in ("consent_verified","partial_permission_verified",
            "debt_verified","execution_authorized","dispatch_enabled","posting_enabled","reservation_created"))
        from database.models.card_consent import SandboxAuthorizationEvidence
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(SandboxAuthorizationEvidence))==1
        updated=record_statement({**statement,"version":2,"outstanding_minor":1500,"installment_remaining_minor":1500})
        assert client.post(stored_url,json=permitted_request).status_code==409
        current={**permitted_request,"expected_snapshot_version":2,"expected_snapshot_fingerprint":updated["fingerprint"]}
        assert client.post(stored_url,json=current).json()["proposed_minor"]==1500
        # Existing unresolved hold is a conservative exclusion, regardless of
        # its snapshot revision. Construct an isolated legacy fixture hold.
        with Session(engine) as db:
            draft=CollectionDraft(application_id=aid,idempotency_key="stored-preview-hold",
                reference="stored-preview-hold",fingerprint="1"*64,provider="iveri",payment_method="card",
                amount_minor=1500,currency="LSL")
            db.add(draft);db.flush()
            legacy=LoanRepaymentHold(application_id=aid,installment_id=item["id"],draft_id=draft.id,
                loan_reference=loan,installment_reference=item["id"],snapshot_version=2,
                snapshot_fingerprint=updated["fingerprint"],amount_minor=1500)
            db.add(legacy);db.commit()
            hold_id,draft_id=legacy.id,draft.id
        assert client.post(stored_url,json=current).status_code==409
        with Session(engine) as db:
            db.delete(db.get(LoanRepaymentHold,hold_id));db.flush()
            db.delete(db.get(CollectionDraft,draft_id));db.commit()
        settled=record_statement({**statement,"version":3,"outstanding_minor":0,"installment_remaining_minor":0})
        final_request={**current,"expected_snapshot_version":3,"expected_snapshot_fingerprint":settled["fingerprint"]}
        final_preview=client.post(stored_url,json=final_request)
        assert final_preview.status_code==200,final_preview.text
        assert final_preview.json()["outcome"]=="nothing_due" and final_preview.json()["proposed_minor"]==0
        assert client.get(schedule_url).json()["installments"]==[item]
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(CollectionDraft))==0
            assert db.scalar(select(func.count()).select_from(LenderRepaymentSnapshot))==7
        held=client.post(hold_url,json=hold)
        assert held.status_code==200,held.text
        assert held.json()["state"]=="sandbox_held" and held.json()["version"]==1
        assert client.post(preview_url,json={**preview,"expected_version":1}).status_code==409
        assert all(held.json()[k] is False for k in ("consent_verified","balance_verified",
            "execution_authorized","dispatch_enabled","posting_enabled","retry_authorized"))
        assert client.post(hold_url,json=hold).status_code==409
        assert client.post(cancel_url,json={"expected_version":0}).status_code==409
        cancelled=client.post(cancel_url,json={"expected_version":1})
        assert cancelled.status_code==200,cancelled.text
        assert cancelled.json()["state"]=="sandbox_cancel"
        assert client.post(preview_url,json={**preview,"expected_version":2}).status_code==409
        assert client.post(hold_url,json={**hold,"expected_version":2}).status_code==409
        assert client.get(schedule_url).json()["installments"]==[cancelled.json()]
        from database.models import PaymentIntent
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(CardInstallment))==1
            assert db.get(CardInstallment,item["id"]).draft_id is None
            assert db.scalar(select(func.count()).select_from(PaymentIntent))==0
            assert db.scalar(select(func.count()).select_from(JournalEntry))==0
        mandate_revoke=mandates_url+"/"+mandate["id"]+"/revoke"
        assert client.post(mandate_revoke,json={"expected_version":1}).status_code==409
        actor.role="developer"
        assert client.post(assessment_url,json=assess).status_code==403
        assert client.post(mandate_revoke,json={"expected_version":0}).status_code==403
        actor.role="platform_admin"
        revoke_url=vault_url+"/"+stored_id+"/revoke"
        actor.role="developer"
        assert client.get(vault_url).status_code==403
        assert client.post(revoke_url,json={"expected_version":0}).status_code==403
        actor.role="platform_admin"
        assert client.post(revoke_url,json={"expected_version":1}).status_code==409
        monkeypatch.setattr(settings,"IVERI_SANDBOX_TOKENIZATION_ENABLED",False)
        revoked=client.post(revoke_url,json={"expected_version":0})
        assert revoked.status_code==200,revoked.text
        assert revoked.json()["state"]=="revoked"
        assert client.get(vault_url).json()["tokens"]==[]
        assert client.post(assessment_url,json=assess).status_code==409
        mandate_revoked=client.post(mandate_revoke,json={"expected_version":0})
        assert mandate_revoked.status_code==200,mandate_revoked.text
        assert mandate_revoked.json()["state"]=="revoked"
        assert client.get(authorization_url).json()["state"]=="revoked"
        assert client.get(authorization_url).json()["terms_sha256"]==authorization["terms_sha256"]
        assert client.post(authorization_url,json=authorization_input).status_code==409
        assert client.post(evidence_preview_url,json=bound_input).status_code==409
        assert client.get(mandates_url).json()["mandates"]==[]
        assert client.get(schedule_url).json()["mandate_state"]=="revoked"
        assert client.get(schedule_url).json()["installments"]==[cancelled.json()]
        assert client.post(mandate_revoke,json={"expected_version":0}).status_code==409
        with Session(engine) as db:
            assert db.get(PaymentToken,stored_id).ciphertext is None
            audit=db.get(AuditLog,record["audit_id"])
            audit.metadata_json={**audit.metadata_json,"outcome":"started"}
            db.commit()
        monkeypatch.setattr(settings,"IVERI_SANDBOX_TOKENIZATION_ENABLED",True)
        assert client.post(token_url,json=token_request).status_code==409
        assert len(token_calls)==2
        monkeypatch.setattr(settings,"IVERI_SANDBOX_TOKENIZATION_ENABLED",False)

        assert client.post(rehearsal_url,json=request).status_code==409
        legacy_report=client.post(rehearsal_url,json={**request,"expected_version":2})
        assert legacy_report.status_code==200,legacy_report.text
        legacy_evidence=legacy_report.json()
        assert legacy_evidence["authentication"]=="legacy" and legacy_evidence["digest_signing"]=="not_applicable"
        assert legacy_evidence["provider_authentication"]=="unverified"
        assert all(legacy_evidence[k] is False for k in ("network_request_sent","authentication_verified",
            "provider_certified","execution_authorized","dispatch_enabled","posting_enabled","live_enabled"))
        assert data["certificate_id"] not in legacy_report.text
        assert data["provider_application_id"] not in legacy_report.text
        monkeypatch.setattr(settings,"IVERI_SANDBOX_READONLY_ENABLED",True)
        assert client.post(enquiry_url,json=enquiry_request).status_code==409
        assert not gateway_calls
        enquiry_request["expected_version"]=2
        response=client.post(enquiry_url,json=enquiry_request)
        assert response.status_code==200,response.text
        evidence=response.json()
        assert evidence["correlated_response"] is True and evidence["http_status"]==200
        assert all(evidence[k] is False for k in ("authentication_verified","provider_certified","payment_verified",
            "execution_authorized","dispatch_enabled","posting_enabled","live_enabled"))
        assert len(gateway_calls)==1 and gateway_calls[0][0]==data["provider_application_id"]
        assert client.post(enquiry_url,json=enquiry_request).status_code==429
        assert len(gateway_calls)==1
        assert enquiry_request["reference"] not in response.text and data["certificate_id"] not in response.text
        with Session(engine) as db:
            audit=db.get(AuditLog,evidence["audit_id"])
            assert audit.metadata_json["command"]=="TransactionStatus"
            assert audit.metadata_json["outcome"]=="correlated_test_response"
            assert enquiry_request["reference"] not in str(audit.metadata_json)
        monkeypatch.setattr(settings,"IVERI_SANDBOX_READONLY_ENABLED",False)
        with Session(engine) as db:
            rows=db.scalars(select(IVeriEnvironmentProfile)).all()
            assert len(rows)==2
            assert all("report-secret" not in x.ciphertext for x in rows)
            for model in (ProviderConfiguration,GatewayProviderConfiguration,JournalEntry):
                assert db.scalar(select(func.count()).select_from(model))==0
            a=db.get(IVeriEnvironmentProfile,aid)
            b=db.get(IVeriEnvironmentProfile,bid)
            a.ciphertext=b.ciphertext
            db.commit()
        damaged=client.get(test).json()
        assert damaged["configuration_valid"] is False
        assert damaged["local_checks"]["scope_bound_envelope"]=="blocked"
        assert damaged["local_checks"]["credential_format"]=="blocked"
        assert damaged["activation_decision"]=="no_go"
        assert client.post(rehearsal_url,json={**request,"expected_version":2}).status_code==409
        with monkeypatch.context() as patch:
            patch.setattr(settings,"DATA_ENCRYPTION_KEY","")
            unavailable=client.get(live).json()
            assert unavailable["local_checks"]["dedicated_encryption_key"]=="blocked"
            assert unavailable["local_checks"]["scope_bound_envelope"]=="blocked"
            assert unavailable["activation_decision"]=="no_go"
    engine.dispose()


def test_uncorrelated_tokenization_evidence_is_sanitized_and_never_retained(monkeypatch):
    from datetime import date,timedelta
    from providers.iveri import tokenization
    from database.models import PaymentToken
    monkeypatch.setattr(settings,"DATA_ENCRYPTION_KEY","synthetic-test-encryption-key-only-12345")
    monkeypatch.setattr(settings,"IVERI_SANDBOX_TOKENIZATION_ENABLED",True)
    engine=create_engine("sqlite://",poolclass=StaticPool,connect_args={"check_same_thread":False})
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        merchant=Merchant(name="Fixture",slug="gateway-error-fixture")
        db.add(merchant);db.flush()
        application=Application(merchant_id=merchant.id,name="Test",environment="test")
        db.add(application);db.commit()
        mid,aid=merchant.id,application.id
    api=FastAPI();api.include_router(router)
    def session():
        with Session(engine) as db:
            yield db
    api.dependency_overrides[get_db]=session
    api.dependency_overrides[get_current_active_user]=lambda:SimpleNamespace(id="fixture-admin",role="platform_admin")
    url=f"/admin/iveri/merchants/{mid}/applications/{aid}/environment-profiles/sandbox"
    data={"expected_version":0,"certificate_id":"11111111-1111-4111-8111-111111111111",
          "provider_application_id":"22222222-2222-4222-8222-222222222222",
          "authentication":"legacy","currency":"LSL","products":["collections"]}
    expiry=date.today().strftime("%m%y")
    request={"expected_version":1,"expiry":expiry,"confirm_acquirer_test_application":True,
             "confirm_legacy_authentication":True,"confirm_acquirer_test_instrument":True,"retain_test_token":True}
    with TestClient(api) as client:
        assert client.put(url,json=data).status_code==200
        for raw,expected,code in (("255","uncorrelated_gateway_error","255"),("private-sentinel","response_review_required",None),
                                  ("0000","response_review_required",None)):
            monkeypatch.setattr(tokenization,"tokenize_approved_test_fixture",
                lambda *args,**kwargs:tokenization.TokenizationEvidence("uncorrelated_gateway_error",200,raw))
            response=client.post(url+"/tokenization-test",json=request)
            assert response.status_code==200,response.text
            result=response.json()
            assert result["outcome"]==expected and result["provider_code"]==code
            assert result["retention_status"]=="not_reported" and result["retained_token_id"] is None
            assert all(result[k] is False for k in ("token_reported","token_retained","authentication_verified",
                "provider_certified","payment_authorized","execution_authorized","dispatch_enabled","posting_enabled","live_enabled"))
            assert "private-sentinel" not in response.text
            with Session(engine) as db:
                audit=db.get(AuditLog,result["audit_id"])
                assert audit.metadata_json["provider_code"]==code
                assert "private-sentinel" not in str(audit.metadata_json)
                assert db.scalar(select(func.count()).select_from(PaymentToken))==0
                audit.created_at-=timedelta(minutes=2);db.commit()
    engine.dispose()


def test_certification_readiness_inventory_is_scoped_read_only_and_fail_closed(monkeypatch):
    from providers.iveri.credential_binding import credential_revision
    from providers.iveri.sandbox_suite import SUITE_VERSION, CASE_NAMES
    from services.audit import write_audit
    monkeypatch.setattr(settings,"DATA_ENCRYPTION_KEY","synthetic-inventory-encryption-key-123456")
    for flag in ("IVERI_SANDBOX_READONLY_ENABLED","IVERI_SANDBOX_TOKENIZATION_ENABLED","IVERI_SANDBOX_DEBIT_TEST_ENABLED"):
        monkeypatch.setattr(settings,flag,False)
    engine=create_engine("sqlite://",poolclass=StaticPool,connect_args={"check_same_thread":False})
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        m=Merchant(name="Inventory",slug="inventory")
        other=Merchant(name="Other",slug="inventory-other")
        db.add_all([m,other]);db.flush()
        a=Application(merchant_id=m.id,name="Test",environment="test")
        b=Application(merchant_id=m.id,name="Other test",environment="test")
        live=Application(merchant_id=m.id,name="Live",environment="live")
        db.add_all([a,b,live]);db.flush()
        mid,aid,bid,lid,oid=m.id,a.id,b.id,live.id,other.id
        db.commit()
    api=FastAPI();api.include_router(router)
    def session():
        with Session(engine) as db:
            yield db
    actor=SimpleNamespace(id="synthetic-admin",role="developer")
    api.dependency_overrides[get_db]=session
    api.dependency_overrides[get_current_active_user]=lambda:actor
    path=lambda app=aid,env="sandbox",merchant=mid:f"/admin/iveri/merchants/{merchant}/applications/{app}/environment-profiles/{env}"
    url=path()+"/certification-readiness"
    data={"expected_version":0,"certificate_id":"11111111-1111-4111-8111-111111111111",
        "provider_application_id":"22222222-2222-4222-8222-222222222222","authentication":"legacy",
        "currency":"LSL","products":["collections"],"max_amount_minor":100000}
    with TestClient(api) as client:
        assert client.get(url).status_code==403
        actor.role="platform_admin"
        assert client.get(path(lid,"production")+"/certification-readiness").status_code==409
        assert client.get(path(merchant=oid)+"/certification-readiness").status_code==404
        initial=client.get(url).json()
        assert initial["profile_version"]==0 and initial["profile_valid"] is False
        assert set(initial["checks"].values())=={"not_recorded"}
        assert client.put(path(),json=data).status_code==200
        with Session(engine) as db:
            row=db.get(IVeriEnvironmentProfile,aid)
            rev=credential_revision(row.ciphertext)
            def audit(action,metadata,app=aid,merchant=mid):
                return write_audit(db,actor_type="user",actor_id="fixture",action=action,
                    resource_type="iveri_environment_profile",resource_id=app,merchant_id=merchant,
                    metadata=metadata)
            common={"environment":"sandbox","profile_version":1,"http_status":200,"observed_at":"fixture"}
            audit("iveri.sandbox_suite.completed",{"environment":"sandbox","source":"offline_fixture",
                "network_request_sent":False,"suite_version":SUITE_VERSION,"passed":len(CASE_NAMES),"total":len(CASE_NAMES)})
            audit("iveri.sandbox_gateway.enquiry",{**common,"command":"TransactionStatus","authentication":"legacy",
                "posting_enabled":False,"outcome":"correlated_test_response"})
            audit("iveri.sandbox_tokenization.attempt",{**common,"command":"PANToken","authentication":"legacy",
                "dispatch_enabled":False,"outcome":"reported_test_token"})
            debit=audit("iveri.sandbox_debit_certification.attempt",{**common,"credential_revision":rev,
                "amount_minor":100,"currency":"LSL","payment_verified":False,"posting_enabled":False,"live_enabled":False,
                "provider_code":"0","outcome":"reported_test_approval","reference":"fixture-reference","trace":"fixture-trace"})
            db.flush()
            status=audit("iveri.sandbox_debit_certification.status",{**common,"debit_audit_id":debit.id,
                "reference":"fixture-reference","trace":"fixture-trace","original_outcome":"reported_test_approval",
                "original_code":"0","provider_code":"0","outcome":"reported_test_approval","comparison":"consistent_reported_outcome"})
            db.flush();sid=status.id;db.commit()
        report=client.get(url)
        assert report.status_code==200,report.text
        result=report.json()
        assert report.headers["cache-control"]=="no-store"
        assert result["checks"]=={"offline_transaction_suite":"offline_only","gateway_enquiry":"reported_only",
            "tokenization":"reported_only","debit_attempt":"reported_only","status_observations":"reported_only"}
        assert result["merchant_debit_attempt_reserved"] is True
        assert result["release_decision"]=="no_go" and len(result["external_blockers"])==6
        assert all(v is False for v in result["network_switches"].values())
        assert all(result[k] is False for k in ("provider_certified","payment_verified","settlement_verified",
            "retry_authorized","execution_authorized","dispatch_enabled","posting_enabled","live_enabled"))
        assert all(secret not in report.text for secret in ("fixture-reference","fixture-trace",rev,data["certificate_id"]))
        other=client.get(path(bid)+"/certification-readiness").json()
        assert other["checks"]["debit_attempt"]=="merchant_attempt_reserved"
        assert other["checks"]["gateway_enquiry"]=="not_recorded"
        with Session(engine) as db:
            status=db.get(AuditLog,sid)
            status.metadata_json={**status.metadata_json,"comparison":"conflicting_reported_outcome"}
            db.commit()
            before=db.scalar(select(func.count()).select_from(AuditLog))
        assert client.get(url).json()["checks"]["status_observations"]=="review_required"
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(AuditLog))==before
            assert db.scalar(select(func.count()).select_from(JournalEntry))==0
        assert client.put(path(),json={**data,"expected_version":1}).status_code==200
        rotated=client.get(url).json()
        assert rotated["profile_version"]==2
        assert all(rotated["checks"][k]=="stale_or_unbound" for k in ("gateway_enquiry","tokenization","debit_attempt","status_observations"))
        assert rotated["merchant_debit_attempt_reserved"] is True
    engine.dispose()


def test_report_request_rehearsal_uses_current_scoped_profile_without_leaking_or_writing(monkeypatch):
    monkeypatch.setattr(settings,"DATA_ENCRYPTION_KEY","synthetic-test-encryption-key-only-12345")
    engine=create_engine("sqlite://",poolclass=StaticPool,connect_args={"check_same_thread":False})
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        m=Merchant(name="Report",slug="report-prep")
        other=Merchant(name="Other",slug="report-other")
        db.add_all([m,other]);db.flush()
        a=Application(merchant_id=m.id,name="Test",environment="test")
        live=Application(merchant_id=m.id,name="Live",environment="live")
        db.add_all([a,live]);db.flush()
        mid,aid,lid,oid=m.id,a.id,live.id,other.id
        db.commit()
    api=FastAPI();api.include_router(router)
    def session():
        with Session(engine) as db:
            yield db
    actor=SimpleNamespace(id="synthetic-admin",role="developer")
    api.dependency_overrides[get_db]=session
    api.dependency_overrides[get_current_active_user]=lambda:actor
    path=lambda app=aid,env="sandbox",merchant=mid:f"/admin/iveri/merchants/{merchant}/applications/{app}/environment-profiles/{env}"
    suffix="/report-request-rehearsal"
    req={"expected_version":1,"acquirer_cycle":"00001"}
    profile={"expected_version":0,"certificate_id":"11111111-1111-4111-8111-111111111111",
        "provider_application_id":"22222222-2222-4222-8222-222222222222","authentication":"legacy",
        "currency":"LSL","products":["collections"],"reporting":{"user_group":"00123",
        "username":"fixture-user","password":"fixture-secret","acquirer":"Nedbank","merchant_usn":"0012345"}}
    with TestClient(api) as client:
        assert client.post(path()+suffix,json=req).status_code==403
        actor.role="platform_admin"
        assert client.post(path(lid,"production")+suffix,json=req).status_code==409
        assert client.post(path(merchant=oid)+suffix,json=req).status_code==404
        assert client.post(path()+suffix,json=req).status_code==409
        assert client.put(path(),json=profile).status_code==200
        with Session(engine) as db:
            audit_count=db.scalar(select(func.count()).select_from(AuditLog))
            ciphertext=db.get(IVeriEnvironmentProfile,aid).ciphertext
        assert client.post(path()+suffix,json={**req,"expected_version":2}).status_code==409
        assert client.post(path()+suffix,json={**req,"mode":"Live"}).status_code==422
        assert client.post(path()+suffix,json={**req,"acquirer_cycle":"bad"}).status_code==422
        response=client.post(path()+suffix,json=req)
        assert response.status_code==200,response.text
        assert response.headers["cache-control"]=="no-store"
        result=response.json()
        assert result["profile_version"]==1 and result["request_prepared"] is True and result["mode"]=="Test"
        assert all(result[k] is False for k in ("bank_authenticated","network_requested","settlement_verified","persisted","posting_enabled","live_enabled"))
        assert not any(x in response.text for x in ("fixture-user","fixture-secret","0012345","11111111","DownloadFile"))
        assert client.get(path()+"/report-rehearsal").status_code==200
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(AuditLog))==audit_count
            assert db.get(IVeriEnvironmentProfile,aid).ciphertext==ciphertext
            assert db.scalar(select(func.count()).select_from(JournalEntry))==0


def test_sandbox_enrollment(monkeypatch):
    from providers.iveri import connectivity_probe, environment_profiles as profiles

    monkeypatch.setattr(settings, "DATA_ENCRYPTION_KEY", "synthetic-sandbox-fixture-key-only-00001")
    monkeypatch.setattr(settings, "IVERI_SANDBOX_READONLY_ENABLED", True)
    network = []
    monkeypatch.setattr(connectivity_probe, "legacy_test_enquiry", lambda *a, **kw: network.append(True))
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        merchant = Merchant(name="Fixture", slug="enrollment")
        other = Merchant(name="Other", slug="other")
        db.add_all([merchant, other])
        db.flush()
        test = Application(merchant_id=merchant.id, name="Test", environment="test")
        live = Application(merchant_id=merchant.id, name="Live", environment="live")
        db.add_all([test, live])
        db.commit()
        mid, oid, aid, lid = merchant.id, other.id, test.id, live.id

    api = FastAPI()
    api.include_router(router)

    def session():
        with Session(engine) as db:
            yield db

    actor = SimpleNamespace(id="test-admin", role="developer")
    api.dependency_overrides[get_db] = session
    api.dependency_overrides[get_current_active_user] = lambda: actor
    base = f"/admin/iveri/merchants/{mid}/applications"
    path = f"{base}/{aid}/environment-profiles/sandbox"
    production = f"{base}/{lid}/environment-profiles/production"
    app_id = "22222222-2222-4222-8222-222222222222"
    group = "0000123456"
    draft = dict(expected_version=0, test_application_id=app_id, user_group=group, confirm_test_application=True)
    certificate = "11111111-1111-4111-8111-111111111111"
    full = dict(expected_version=0, provider_application_id=app_id, certificate_id=certificate, authentication="legacy")
    complete = dict(expected_version=1, use_saved_test_ids=True, certificate_id=certificate, authentication="legacy")
    with TestClient(api) as client:
        assert client.put(path, json=draft).status_code == 403
        actor.role = "platform_admin"
        assert client.put(path.replace(mid, oid), json=draft).status_code == 404
        assert client.put(production, json=draft).status_code == 409
        assert client.put(path.replace(aid, lid), json=draft).status_code == 404
        assert client.put(path, json={**complete, "expected_version": 0}).status_code == 409
        for change in ({"confirm_test_application": False}, {"user_group": "1e5"},
                       {"test_application_id": "0" * 32}, {"certificate_id": certificate},
                       {"password": "private-test-value"}, {"provider_application_id": app_id}):
            denied = client.put(path, json={**draft, **change})
            assert denied.status_code == 422
            assert all(value not in denied.text for value in (app_id, group, "private-test-value"))
        with monkeypatch.context() as patch:
            patch.setattr(settings, "DATA_ENCRYPTION_KEY", "")
            assert client.put(path, json=draft).status_code == 409
        response = client.put(path, json=draft)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        assert app_id not in response.text and group not in response.text
        status = response.json()
        assert client.get(path).json() == status
        assert status["version"] == 1 and status["state"] == "certificate_pending"
        assert status["activation_decision"] == "no_go"
        assert status["local_checks"]["credential_format"] == "blocked"
        assert status["local_checks"]["staged_profile"] == "blocked"
        assert all(status[k] is False for k in ("configuration_valid", "reporting_configured",
                   "authentication_verified", "dispatch_enabled", "posting_enabled", "live_enabled"))
        with Session(engine) as db:
            row = db.get(IVeriEnvironmentProfile, aid)
            assert app_id not in row.ciphertext and group not in row.ciphertext
            audit = db.scalar(select(AuditLog).where(AuditLog.action == "iveri.environment_profile.pending_certificate"))
            assert audit and all(value not in str(audit.metadata_json) for value in (app_id, group))
            assert not profiles.summary(row, "sandbox", oid)["configuration_valid"]
            assert profiles.summary(row, "sandbox", oid)["state"] != "certificate_pending"
        assert client.put(path, json=draft).status_code == 409
        assert client.put(path, json={**draft, "expected_version": 1}).status_code == 409
        assert client.put(production, json=full).status_code == 409
        assert client.put(path, json={**full, "expected_version": 1}).status_code == 409
        rehearsal = dict(expected_version=1, confirm_offline_only=True)
        assert client.post(path + "/authentication-rehearsal", json=rehearsal).status_code == 409
        enquiry = dict(expected_version=1, reference="offline-check", confirm_acquirer_test_application=True,
                       confirm_legacy_authentication=True, confirm_readonly_only=True)
        assert client.post(path + "/gateway-enquiry", json=enquiry).status_code == 409
        assert network == []
        suite = client.post(path + "/transaction-suite", json={"confirm_synthetic_only": True}).json()
        assert suite["passed"] == suite["total"] == 11 and suite["network_request_sent"] is False
        assert client.put(path, json={**complete, "expected_version": 0}).status_code == 409
        assert client.put(path, json={**complete, "provider_application_id": app_id}).status_code == 422
        assert client.put(path, json={**complete, "authentication": "digest"}).status_code == 422
        reporting = dict(username="test-user", password="test-password", acquirer="Nedbank", merchant_usn="012345")
        result = client.put(path, json={**complete, "reporting": reporting})
        assert result.status_code == 200, result.text
        assert all(value not in result.text for value in (group, app_id, certificate, "test-password"))
        assert result.json()["configuration_valid"] and result.json()["reporting_configured"]
        assert result.json()["version"] == 2 and result.json()["state"] == "staged"
        with Session(engine) as db:
            stored = profiles._decode(db.get(IVeriEnvironmentProfile, aid), mid)
            assert str(stored.provider_application_id) == app_id and stored.reporting.user_group == group
            assert stored.reporting.password.get_secret_value() == "test-password"
        assert client.put(path, json={**draft, "expected_version": 2}).status_code == 409
        assert client.post(path + "/revoke", json={"expected_version": 2}).status_code == 200
        assert client.put(path, json={**draft, "expected_version": 3}).status_code == 200
        assert client.post(path + "/revoke", json={"expected_version": 4}).json()["state"] == "revoked"
        assert client.put(path, json={**complete, "expected_version": 5}).status_code == 409
        with Session(engine) as db:
            assert db.get(IVeriEnvironmentProfile, aid).ciphertext == ""
        assert network == []
    engine.dispose()
