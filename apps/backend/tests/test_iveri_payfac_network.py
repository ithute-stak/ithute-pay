from types import SimpleNamespace
from dataclasses import replace
from datetime import date
from decimal import Decimal
import pytest
from services.payfac_routing import resolve_recurring_route, plan_scoped_payfac_repayment, PayfacRouteError
from providers.iveri.cards import CardToken
from providers.iveri.recurring import MandateFixture
from providers.iveri.collection_planner import RepaymentFixture
from uuid import uuid4
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from database.base import Base
from database.config.config import settings
from database.models import Application, Merchant, PlatformMerchantSettings, JournalEntry, PaymentIntent
from database.models.iveri_payfac import IVeriPayfacProfile, IVeriPayfacRecurringMapping
from database.session import get_db
from core.access_control import get_current_active_user
from providers.iveri.environment_profiles import ProfileInput, save_profile, revoke_profile
from routers.iveri_payfac import router


def test_payfac_network_isolated_reviewed_routes(monkeypatch):
    monkeypatch.setattr(settings, "DATA_ENCRYPTION_KEY", "synthetic-test-encryption-key-only-12345")
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread":False})
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        merchants = [Merchant(name=n, slug=n.lower()) for n in ("Master", "Alpha", "Beta")]
        db.add_all(merchants); db.flush()
        apps = [Application(merchant_id=m.id, name="Test", environment="test") for m in merchants]
        live = Application(merchant_id=merchants[1].id, name="Live", environment="live")
        recurring = Application(merchant_id=merchants[0].id, name="Recurring", environment="test")
        other_recurring = Application(merchant_id=merchants[0].id, name="Other recurring", environment="test")
        initial_only = Application(merchant_id=merchants[0].id, name="Initial only", environment="test")
        db.add_all([*apps, live, recurring, other_recurring, initial_only]); db.flush()
        recurring_id, other_id, initial_only_id = recurring.id, other_recurring.id, initial_only.id
        mids = [m.id for m in merchants]
        aids = [a.id for a in apps]
        live_id = live.id
        db.add(PlatformMerchantSettings(merchant_id=mids[0], active=True))
        save_profile(db, merchant_id=mids[0], application_id=aids[0], environment="sandbox",
                     data=ProfileInput(expected_version=0, certificate_id=uuid4(),
                         provider_application_id=uuid4(), authentication="digest",
                         digest_secret="synthetic-private-secret", products=["collections","recurring"]))
        for aid, products in ((recurring_id, ["recurring"]), (other_id, ["recurring"]),
                              (initial_only_id, ["collections"])):
            save_profile(db, merchant_id=mids[0], application_id=aid, environment="sandbox",
                         data=ProfileInput(expected_version=0, certificate_id=uuid4(),
                            provider_application_id=uuid4(), authentication="legacy", products=products))
        db.commit()
    api = FastAPI()
    api.include_router(router)
    def session():
        with Session(engine) as db:
            yield db
    actor = SimpleNamespace(id=str(uuid4()), role="platform_admin")
    api.dependency_overrides[get_db] = session
    api.dependency_overrides[get_current_active_user] = lambda: actor
    def path(mid, aid):
        return f"/admin/iveri/payfac/merchants/{mid}/applications/{aid}"
    alpha, beta = path(mids[1],aids[1]), path(mids[2],aids[2])
    def terms(sub_id):
        return dict(master_application_id=aids[0], sub_id=sub_id, name="Synthetic lender",
                    city="Maseru", region="Maseru", postal_code="100", address="Synthetic Street",
                    category_code="5311", settlement_reference=str(uuid4()), funding_reference=str(uuid4()))
    a, b = terms("TEST-ALPHA"), terms("TEST-BETA")
    import httpx
    def no_network(*args, **kwargs):
        raise AssertionError("PayFac rehearsal must not access the network")
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", no_network)
    with TestClient(api) as client:
        actor.role = "merchant_admin"
        assert client.post(alpha,json=a).status_code == 403
        preview_url = alpha + "/installments/" + str(uuid4()) + "/settlement-preview"
        data = {"provider_cost_minor": 30, "confirm_synthetic_only": True}
        assert client.post(preview_url, json=data).status_code == 403
        actor.role = "platform_admin"
        assert client.post(preview_url, json={**data,"confirm_synthetic_only":False}).status_code == 422
        assert client.post(preview_url, json={**data,"provider_cost_minor":True}).status_code == 422
        assert client.post(preview_url, json={**data,"bank_account":"not-accepted"}).status_code == 422
        assert client.post(preview_url, json=data).status_code == 409
        assert client.post(path(mids[1],live_id),json=a).status_code == 404
        assert client.post(path(mids[2],aids[1]),json=a).status_code == 404
        assert client.post(path(mids[0],aids[0]),json=a).status_code == 409
        assert client.post(alpha,json={**a,"live_enabled":True}).status_code == 422
        assert client.post(alpha,json={**a,"sub_id":"REAL-ALPHA"}).status_code == 422
        response = client.post(alpha,json=a)
        assert response.status_code == 201,response.text
        assert response.json()["state"] == "pending"
        assert client.get(alpha+"/route-preview").status_code == 409
        assert client.post(alpha+"/disbursements/"+str(uuid4()),json=dict(
            confirm_synthetic_only=True,borrower_reference=str(uuid4()),principal_minor=1,
            commission_bps=0,provider_cost_minor=0)).status_code == 409
        assert client.post(alpha+"/review").status_code == 409
        assert client.post(beta,json={**b,"sub_id":a["sub_id"]}).status_code == 409
        assert client.post(beta,json={**b,"funding_reference":a["settlement_reference"]}).status_code == 409
        destination = path(mids[0],aids[0])+"/commission-destination"
        ref = str(uuid4())
        data = dict(account_reference=ref,confirm_synthetic_only=True)
        assert client.post(alpha+"/commission-destination",json=data).status_code == 409
        assert client.post(destination,json={**data,"account_reference":a["funding_reference"]}).status_code == 409
        assert client.post(destination,json={**data,"confirm_synthetic_only":False}).status_code == 422
        assert client.post(destination,json={**data,"bank_account":"not-accepted"}).status_code == 422
        actor.role = "merchant_admin"
        assert client.post(destination,json=data).status_code == 403
        actor.role = "platform_admin"
        response = client.post(destination,json=data)
        assert response.status_code == 201,response.text
        assert response.json()["state"] == "pending"
        assert client.post(destination,json=data).status_code == 409
        assert client.post(destination+"/review").status_code == 409
        assert client.post(beta,json={**b,"settlement_reference":ref}).status_code == 409
        assert client.post(beta,json={**b,"funding_reference":ref}).status_code == 409
        assert client.post(beta,json=b).status_code == 201
        actor.id = str(uuid4())
        reviewed = client.post(destination+"/review")
        assert reviewed.status_code == 200,reviewed.text
        assert reviewed.json()["state"] == "reviewed"
        assert reviewed.json()["bank_accounts_verified"] is False
        assert client.get(destination).json() == reviewed.json()
        assert client.get(alpha+"/commission-destination").status_code == 404
        assert client.get(destination).headers["cache-control"] == "no-store"
        assert client.post(destination+"/suspend").status_code == 200
        assert client.get(destination).json()["state"] == "suspended"
        assert client.post(destination+"/review").status_code == 409
        assert client.post(destination,json=data).status_code == 409
        split_url = alpha+"/installments/"+str(uuid4())+"/split-reconciliation"
        report = dict(confirm_synthetic_only=True,report_reference=str(uuid4()),company_reference=a["settlement_reference"],
            commission_reference=ref,merchant_sub_id="TEST-ALPHA",gross_minor=1000,provider_cost_minor=30,
            company_bank_minor=960,platform_bank_minor=10)
        assert client.post(split_url,json=report).status_code == 409
        assert client.get(split_url).status_code == 404
        assert client.post(split_url,json={**report,"confirm_synthetic_only":False}).status_code == 422
        assert client.post(split_url,json={**report,"gross_minor":True}).status_code == 422
        actor.role = "merchant_admin"
        assert client.post(split_url,json=report).status_code == 403
        assert client.get(split_url).status_code == 403
        actor.role = "platform_admin"
        for url, sub_id in ((alpha,"TEST-ALPHA"),(beta,"TEST-BETA")):
            assert client.post(url+"/review").status_code == 200
            response = client.get(url+"/route-preview")
            assert response.status_code == 200,response.text
            result = response.json()
            assert result["merchant_fields"]["MerchantSubID"] == sub_id
            assert result["settlement_model"] == "provider_direct"
            assert result["provider_mode"] == "Test"
            for flag in ("bank_accounts_verified","provider_certified","dispatch_enabled",
                         "posting_enabled","execution_authorized","live_enabled"):
                assert result[flag] is False
            assert response.headers["cache-control"] == "no-store"
            assert "CertificateID" not in response.text and "synthetic-private-secret" not in response.text
        assert client.get(path(mids[2],aids[1])+"/route-preview").status_code == 404
        # A disbursement is independent of recurring collection credentials.
        loan = str(uuid4())
        ad, bd = alpha+"/disbursements/"+loan, beta+"/disbursements/"+loan
        instruction = dict(confirm_synthetic_only=True, borrower_reference=str(uuid4()),
                           principal_minor=100025, commission_bps=200, provider_cost_minor=35)
        actor.role = "merchant_admin"
        assert client.post(ad,json=instruction).status_code == 403
        assert client.get(ad).status_code == 403
        assert client.post(ad+"/review").status_code == 403
        actor.role = "platform_admin"
        for changes in ({"confirm_synthetic_only":False}, {"principal_minor":True},
                        {"commission_bps":10001}, {"funding_reference":a["funding_reference"]},
                        {"bank_account":"not-accepted"}, {"live_enabled":True}):
            assert client.post(ad,json={**instruction,**changes}).status_code == 422
        for invalid_ref in (a["funding_reference"], b["settlement_reference"], ref):
            assert client.post(ad,json={**instruction,"borrower_reference":invalid_ref}).status_code == 409
        assert client.post(path(mids[1],live_id)+"/disbursements/"+loan,json=instruction).status_code == 404
        response = client.post(ad,json=instruction)
        assert response.status_code == 201,response.text
        frozen=response.json()
        assert frozen["state"] == "pending"
        assert frozen["funding_reference"] == a["funding_reference"]
        assert frozen["borrower_credit_minor"] == 100025
        assert frozen["commission_minor"] == 2001
        assert frozen["lender_debit_minor"] == 102061
        assert all(frozen[flag] is False for flag in (
            "execution_authorized","posting_enabled","dispatch_enabled","live_enabled",
            "bank_disbursement_approved","bank_accounts_verified","funds_verified","provider_certified"))
        assert response.headers["cache-control"] == "no-store"
        assert "CertificateID" not in response.text and "synthetic-private-secret" not in response.text
        assert client.get(bd).status_code == 404
        assert client.post(bd+"/review").status_code == 404
        assert client.get(path(mids[2],aids[1])+"/disbursements/"+loan).status_code == 404
        repeated=client.post(ad,json=instruction)
        assert repeated.status_code == 200 and repeated.json() == frozen
        assert client.post(ad,json={**instruction,"principal_minor":1}).status_code == 409
        assert client.post(ad+"/review").status_code == 409
        assert client.post(bd,json=instruction).status_code == 201
        assert client.get(bd).json()["funding_reference"] == b["funding_reference"]
        actor.id=str(uuid4())
        response=client.post(ad+"/review")
        assert response.status_code == 200,response.text
        assert response.json() == {**frozen,"state":"reviewed"}
        assert client.post(ad+"/review").status_code == 409
        # Phase 5B: reviewed instructions alone cannot produce a positive rehearsal match.
        borrower = instruction["borrower_reference"]
        ab, bb = alpha+"/beneficiaries/"+borrower, beta+"/beneficiaries/"+borrower
        ready_url = ad+"/readiness"
        account = str(uuid4())
        beneficiary_input = dict(confirm_synthetic_only=True,account_reference=account)
        assert client.get(ready_url).json()["readiness_reason"] == "beneficiary_missing"
        assert client.get(bd+"/readiness").json()["readiness_reason"] == "instruction_not_reviewed"
        actor.role = "merchant_admin"
        assert client.get(ready_url).status_code == 403
        assert client.post(ab,json=beneficiary_input).status_code == 403
        assert client.post(ab+"/review").status_code == 403
        assert client.post(ab+"/suspend").status_code == 403
        assert client.get(ab).status_code == 403
        actor.role = "platform_admin"
        for changes in ({"confirm_synthetic_only":False}, {"confirm_synthetic_only":1},
                        {"bank_account":"not-accepted"}, {"funding_reference":a["funding_reference"]},
                        {"account_reference":"00000000-0000-0000-0000-000000000000"}):
            assert client.post(ab,json={**beneficiary_input,**changes}).status_code == 422
        for invalid_ref in (borrower,a["funding_reference"],b["settlement_reference"],ref):
            assert client.post(ab,json={**beneficiary_input,"account_reference":invalid_ref}).status_code == 409
        assert client.post(path(mids[1],live_id)+"/beneficiaries/"+borrower,json=beneficiary_input).status_code == 404
        response=client.post(ab,json=beneficiary_input)
        assert response.status_code == 201,response.text
        assert response.json()["state"] == "pending"
        assert response.json()["funding_reference"] == a["funding_reference"]
        assert response.json()["beneficiary_verified"] is False
        assert client.post(ab,json=beneficiary_input).status_code == 200
        assert client.post(ab,json={**beneficiary_input,"account_reference":str(uuid4())}).status_code == 409
        assert client.get(bb).status_code == 404
        assert client.get(path(mids[2],aids[1])+"/beneficiaries/"+borrower).status_code == 404
        assert client.post(bb,json=beneficiary_input).status_code == 409
        beta_account=str(uuid4())
        assert client.post(bb,json={**beneficiary_input,"account_reference":beta_account}).status_code == 201
        assert client.post(ab+"/review").status_code == 409
        assert client.get(ready_url).json()["readiness_reason"] == "beneficiary_not_reviewed"
        actor.id=str(uuid4())
        assert client.post(ab+"/review").status_code == 200
        assert client.post(bb+"/review").status_code == 200
        assert client.post(ab+"/review").status_code == 409
        response=client.get(ready_url)
        assert response.status_code == 200,response.text
        result=response.json()
        assert result["rehearsal_ready"] is True and result["readiness_reason"] == "synthetic_match"
        assert result["beneficiary_account_reference"] == account
        assert result["funding_reference"] == a["funding_reference"]
        assert result["borrower_credit_minor"] == 100025
        assert all(result[flag] is False for flag in ("execution_authorized","posting_enabled",
            "dispatch_enabled","live_enabled","bank_disbursement_approved","bank_accounts_verified",
            "funds_verified","provider_certified","beneficiary_verified"))
        assert response.headers["cache-control"] == "no-store"
        assert "CertificateID" not in response.text and "synthetic-private-secret" not in response.text
        # A suspended beneficiary blocks even an independently reviewed loan.
        beta_ready=beta+"/disbursements/"+str(uuid4())
        assert client.post(beta_ready,json=instruction).status_code == 201
        actor.id=str(uuid4())
        assert client.post(beta_ready+"/review").status_code == 200
        assert client.get(beta_ready+"/readiness").json()["beneficiary_account_reference"] == beta_account
        assert client.post(bb+"/suspend").status_code == 200
        blocked=client.get(beta_ready+"/readiness").json()
        assert blocked["rehearsal_ready"] is False
        assert blocked["readiness_reason"] == "beneficiary_not_reviewed"
        assert blocked["beneficiary_account_reference"] is None
        assert client.get(bb).json()["state"] == "suspended"
        assert client.post(bb+"/review").status_code == 409
        assert client.post(bb,json={**beneficiary_input,"account_reference":beta_account}).status_code == 409
        assert client.get(ready_url).json()["rehearsal_ready"] is True
        pending=alpha+"/disbursements/"+str(uuid4())
        assert client.post(pending,json=instruction).status_code == 201
        actor.id=str(uuid4())
        # Legacy company profiles are unaffected until a recurring mapping is proposed.
        am, bm = alpha+"/recurring-mapping", beta+"/recurring-mapping"
        payload = dict(recurring_application_id=recurring_id, expected_recurring_profile_version=1)
        assert client.get(am).status_code == 404
        assert client.get(alpha+"/route-preview").status_code == 200
        actor.role = "merchant_admin"
        assert client.post(am,json=payload).status_code == 403
        actor.role = "platform_admin"
        assert client.post(am,json={**payload,"recurring_application_id":aids[0]}).status_code == 409
        assert client.post(am,json={**payload,"recurring_application_id":aids[2]}).status_code == 404
        assert client.post(am,json={**payload,"recurring_application_id":initial_only_id}).status_code == 409
        assert client.post(am,json={**payload,"expected_recurring_profile_version":2}).status_code == 409
        assert client.post(am,json={**payload,"live_enabled":True}).status_code == 422
        response = client.post(am,json=payload)
        assert response.status_code == 201,response.text
        assert response.json()["mapping_state"] == "pending"
        assert client.post(am,json=payload).status_code == 409
        assert client.get(am+"/route-preview").status_code == 409
        with Session(engine) as db, pytest.raises(PayfacRouteError):
            resolve_recurring_route(db, merchant_id=mids[1], application_id=aids[1])
        assert client.post(am+"/review").status_code == 409
        assert client.post(bm,json={**payload,"recurring_application_id":other_id}).status_code == 409
        assert client.post(bm,json=payload).status_code == 201
        actor.id = str(uuid4())
        for url, sub_id in ((am,"TEST-ALPHA"),(bm,"TEST-BETA")):
            assert client.post(url+"/review").status_code == 200
            response = client.get(url+"/route-preview")
            assert response.status_code == 200,response.text
            result = response.json()
            assert result["initial_application_id"] == aids[0]
            assert result["recurring_application_id"] == recurring_id
            assert result["mapping_state"] == "reviewed"
            assert result["merchant_fields"]["MerchantSubID"] == sub_id
            assert all(result[flag] is False for flag in ("live_enabled","dispatch_enabled",
                "execution_authorized","posting_enabled","provider_certified"))
            assert "CertificateID" not in response.text
        assert client.get(path(mids[2],aids[1])+"/recurring-mapping/route-preview").status_code == 404
        # Same recurring master, different tenant identities. The planner never
        # consumes caller-supplied routing metadata or mutates financial records.
        day = date(2027, 1, 31)
        terms = dict(today=day, expected_mandate_version=0, reference="loan-fixture", trace="attempt-fixture")
        with Session(engine) as db:
            for i, sub_id in ((1, "TEST-ALPHA"), (2, "TEST-BETA")):
                scope = dict(merchant_id=mids[i], application_id=aids[i])
                route = resolve_recurring_route(db, **scope)
                assert route.merchant_fields()["MerchantSubID"] == sub_id
                mandate = MandateFixture(mids[i], "customer-fixture", "consent-fixture",
                    route.initial_config.test_application_id, route.recurring_config.test_application_id,
                    CardToken(str(uuid4()), "4242........4242", "1229"), "LSL",
                    Decimal("1000"), day, day, (day,))
                repayment = RepaymentFixture(mids[i], "customer-fixture", "LSL", day,
                    25000, 50000, 0, 100000, 50000, partial_amount_allowed=True)
                decision = plan_scoped_payfac_repayment(db, **scope, mandate=mandate, repayment=repayment, **terms)
                assert decision.planned_minor == 25000
                assert decision.request["Transaction"]["MerchantSubID"] == sub_id
                assert decision.request["Transaction"]["Mode"] == "Test"
                assert not any((decision.dispatch_enabled, decision.execution_authorized,
                                decision.posting_enabled, decision.retry_authorized))
                assert plan_scoped_payfac_repayment(db, **scope, mandate=mandate,
                    repayment=replace(repayment, prior_attempt="unknown"), **terms).request is None
                for wrong in (replace(mandate, merchant_id=mids[3-i]),
                              replace(mandate, initial_application_id=str(uuid4())),
                              replace(mandate, recurring_application_id=str(uuid4()))):
                    with pytest.raises(ValueError):
                        plan_scoped_payfac_repayment(db, **scope, mandate=wrong, repayment=repayment, **terms)
                with pytest.raises(ValueError):
                    plan_scoped_payfac_repayment(db, **scope, mandate=mandate,
                        repayment=replace(repayment, customer_id="other"), **terms)
                with pytest.raises(PayfacRouteError):
                    resolve_recurring_route(db, merchant_id=mids[3-i], application_id=aids[i])
            with pytest.raises(PayfacRouteError):
                resolve_recurring_route(db, merchant_id=mids[1], application_id=live_id)
        assert client.post(alpha+"/suspend").status_code == 200
        assert client.get(ad).json()["state"] == "reviewed"
        blocked=client.get(ready_url).json()
        assert blocked["rehearsal_ready"] is False and blocked["readiness_reason"] == "route_unavailable"
        assert blocked["beneficiary_account_reference"] is None
        assert client.get(ab).json()["state"] == "reviewed"
        assert client.post(ab+"/suspend").status_code == 200
        assert client.get(ab).json()["state"] == "suspended"
        assert client.post(pending+"/review").status_code == 409
        assert client.post(ad,json=instruction).status_code == 409
        assert client.get(am+"/route-preview").status_code == 409
        with Session(engine) as db, pytest.raises(PayfacRouteError):
            resolve_recurring_route(db, merchant_id=mids[1], application_id=aids[1])
        with Session(engine) as db:
            revoke_profile(db, merchant_id=mids[0], application_id=recurring_id,
                           environment="sandbox", expected_version=1)
            db.commit()
        assert client.get(bm+"/route-preview").status_code == 409
        with Session(engine) as db, pytest.raises(PayfacRouteError):
            resolve_recurring_route(db, merchant_id=mids[2], application_id=aids[2])
        # A revoked role cannot be renewed until a newer staged version exists.
        renewal = dict(expected_previous_version=1, expected_recurring_profile_version=3)
        assert client.post(bm+"/renew", json=renewal).status_code == 409
        with Session(engine) as db:
            original = db.get(IVeriPayfacRecurringMapping, aids[2])
            original_actors = (original.proposed_by, original.reviewed_by)
            save_profile(db, merchant_id=mids[0], application_id=recurring_id, environment="sandbox",
                data=ProfileInput(expected_version=2, certificate_id=uuid4(),
                    provider_application_id=uuid4(), authentication="legacy", products=["recurring"]))
            db.commit()
        assert client.get(bm+"/route-preview").status_code == 409
        actor.role = "merchant_admin"
        assert client.post(bm+"/renew", json=renewal).status_code == 403
        assert client.get(bm+"/history").status_code == 403
        actor.role = "platform_admin"
        assert client.post(am+"/renew", json=renewal).status_code == 409  # suspended company
        assert client.post(bm+"/renew", json={**renewal, "expected_previous_version":2}).status_code == 409
        assert client.post(bm+"/renew", json={**renewal, "expected_recurring_profile_version":1}).status_code == 409
        assert client.post(bm+"/renew", json={**renewal, "recurring_application_id":other_id}).status_code == 422
        response = client.post(bm+"/renew", json=renewal)
        assert response.status_code == 201, response.text
        assert response.json()["mapping_state"] == "pending"
        assert response.json()["recurring_profile_version"] == 3
        assert response.json()["recurring_application_id"] == recurring_id
        assert client.post(bm+"/renew", json=renewal).status_code == 409
        assert client.get(bm+"/route-preview").status_code == 409
        assert client.post(bm+"/review", json={"expected_recurring_profile_version":3}).status_code == 409
        actor.id = str(uuid4())
        assert client.post(bm+"/review").status_code == 409
        assert client.post(bm+"/review", json={"expected_recurring_profile_version":1}).status_code == 409
        assert client.post(bm+"/review", json={"expected_recurring_profile_version":3}).status_code == 200
        result = client.get(bm+"/route-preview").json()
        assert result["recurring_profile_version"] == 3 and result["mapping_state"] == "reviewed"
        assert result["merchant_fields"]["MerchantSubID"] == "TEST-BETA"
        assert result["execution_authorized"] is False and result["settlement_model"] == "provider_direct"
        history = client.get(bm+"/history")
        assert history.status_code == 200 and history.headers["cache-control"] == "no-store"
        prior = history.json()["history"]
        assert len(prior) == 1
        assert (prior[0]["proposed_by"], prior[0]["reviewed_by"]) == original_actors
        assert prior[0]["recurring_profile_version"] == 1 and prior[0]["replacement_profile_version"] == 3
        assert prior[0]["mapping_state"] == "reviewed"
        assert client.get(bm+"/history?before_version=1").json()["history"] == []
        assert client.get(am+"/history").json()["history"] == []
        assert client.get(path(mids[1],aids[2])+"/recurring-mapping/history").status_code == 404
        assert client.get(alpha+"/route-preview").status_code == 409
        assert client.get(beta+"/route-preview").status_code == 200
        with Session(engine) as db:
            revoke_profile(db, merchant_id=mids[0], application_id=aids[0],
                           environment="sandbox", expected_version=1)
            db.commit()
        assert client.get(beta+"/route-preview").status_code == 409
        assert client.post(bd+"/review").status_code == 409
        assert client.get(bd).json()["state"] == "pending"
        renewal = dict(expected_previous_version=1, expected_master_profile_version=3)
        # A revoked master cannot be renewed until a new staged version exists.
        assert client.post(beta+"/renew",json=renewal).status_code == 409
        with Session(engine) as db:
            original = db.get(IVeriPayfacProfile, aids[2])
            original_actors = (original.proposed_by, original.reviewed_by)
            save_profile(db, merchant_id=mids[0], application_id=aids[0], environment="sandbox",
                data=ProfileInput(expected_version=2,certificate_id=uuid4(),provider_application_id=uuid4(),
                    authentication="legacy",products=["collections"]))
            db.commit()
        actor.role = "merchant_admin"
        assert client.post(beta+"/renew",json=renewal).status_code == 403
        assert client.get(beta+"/history").status_code == 403
        assert client.post(destination+"/renew",json=renewal).status_code == 403
        assert client.get(destination+"/history").status_code == 403
        actor.role = "platform_admin"
        assert client.post(destination+"/renew",json=renewal).status_code == 409
        assert client.get(destination+"/history").json()["history"] == []
        assert client.get(alpha+"/commission-destination/history").status_code == 404
        assert client.post(destination+"/renew",json={**renewal,"account_reference":str(uuid4())}).status_code == 422
        assert client.post(alpha+"/renew",json=renewal).status_code == 409
        assert client.post(beta+"/renew",json={**renewal,"expected_previous_version":2}).status_code == 409
        assert client.post(beta+"/renew",json={**renewal,"expected_master_profile_version":1}).status_code == 409
        for forbidden in ("master_application_id","sub_id","funding_reference","settlement_reference"):
            assert client.post(beta+"/renew",json={**renewal,forbidden:str(uuid4())}).status_code == 422
        assert client.get(beta+"/route-preview").status_code == 409
        old = client.get(beta).json()
        response = client.post(beta+"/renew",json=renewal)
        assert response.status_code == 201,response.text
        result = response.json()
        assert result == {**old,"state":"pending","master_profile_version":3}
        assert client.post(beta+"/renew",json=renewal).status_code == 409
        assert client.get(beta+"/route-preview").status_code == 409
        assert client.get(bm+"/route-preview").status_code == 409
        assert client.post(beta+"/review",json={"expected_master_profile_version":3}).status_code == 409
        actor.id = str(uuid4())
        assert client.post(beta+"/review").status_code == 409
        assert client.post(beta+"/review",json={"expected_master_profile_version":1}).status_code == 409
        assert client.post(beta+"/review",json={"expected_master_profile_version":3}).status_code == 200
        assert client.get(beta+"/route-preview").json()["master_profile_version"] == 3
        assert client.get(bm+"/route-preview").status_code == 200
        assert client.get(alpha+"/route-preview").status_code == 409
        response = client.get(beta+"/history")
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        prior = response.json()["history"]
        assert len(prior) == 1 and prior[0]["master_profile_version"] == 1
        assert prior[0]["replacement_profile_version"] == 3
        assert (prior[0]["proposed_by"],prior[0]["reviewed_by"]) == original_actors
        assert prior[0]["funding_reference"] == b["funding_reference"]
        assert prior[0]["state"] == "reviewed" and prior[0]["live_enabled"] is False
        assert client.get(beta+"/history?before_version=1").json()["history"] == []
        assert client.get(alpha+"/history").json()["history"] == []
        assert client.get(path(mids[1],aids[2])+"/history").status_code == 404
        assert client.post(bd+"/review").status_code == 409
        assert client.post(bd,json=instruction).status_code == 409
        assert client.get(bd).json()["master_profile_version"] == 1
        # Even after company reapproval the suspended beneficiary cannot reactivate.
        assert client.post(bb+"/renew",json=renewal).status_code == 409
        assert client.get(bb+"/history").json()["history"] == []
        assert client.get(ab+"/history").json()["history"] == []
        actor.role = "merchant_admin"
        assert client.get(bb+"/history").status_code == 403
        assert client.post(bb+"/renew",json=renewal).status_code == 403
        actor.role = "platform_admin"
    with Session(engine) as db:
        from database.models.iveri_payfac import IVeriPayfacDisbursement, IVeriPayfacBeneficiary
        assert db.scalar(select(func.count()).select_from(IVeriPayfacBeneficiary)) == 2
        assert db.scalar(select(func.count()).select_from(IVeriPayfacDisbursement)) == 4
        assert db.scalar(select(func.count()).select_from(IVeriPayfacProfile)) == 2
        assert db.scalar(select(func.count()).select_from(IVeriPayfacRecurringMapping)) == 2
        assert db.scalar(select(func.count()).select_from(JournalEntry)) == 0
        assert db.scalar(select(func.count()).select_from(PaymentIntent)) == 0
    engine.dispose()


@pytest.mark.parametrize("gross,cost,commission", [(1000,30,10),(1000,0,0),(1,0,1),(1000,500,500)])
def test_payfac_settlement_allocation_conserves_gross(gross,cost,commission):
    from services.payfac_settlement import settlement_alternatives
    choices = settlement_alternatives(gross,cost,commission)
    default, split = choices["default_separate_invoice"], choices["candidate_direct_split"]
    for choice in (default, split):
        assert sum(choice[k] for k in ("company_bank_minor","provider_cost_minor","platform_bank_minor")) == gross
        assert choice["company_bank_minor"] - choice["illustrative_separate_commission_minor"] == gross-cost-commission
    assert default["platform_bank_minor"] == split["illustrative_separate_commission_minor"] == 0


@pytest.mark.parametrize("values", [(0,0,0),(100,-1,0),(100,0,-1),(100,90,11),(True,0,0),(100,1.5,0)])
def test_payfac_settlement_rejects_invalid_allocation(values):
    from services.payfac_settlement import settlement_alternatives
    with pytest.raises(ValueError):
        settlement_alternatives(*values)



def test_payfac_developer_read_api_real_authentication(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from fastapi import Depends
    from core.access_control import merchant_context
    from database.models import ApiKey
    from database.models.tenancy import TenantMerchantContract
    from database.models.iveri_payfac import IVeriPayfacBeneficiary, IVeriPayfacDisbursement
    from routers.tenant_credentials import _safe_scopes
    from services.security_service import sha256_text
    from services import payfac_beneficiary as beneficiary, payfac_disbursement as disbursement
    import httpx

    scope_name = "payments:disbursements:test"
    assert _safe_scopes({scope_name})
    assert not _safe_scopes({scope_name, "events:read"})
    assert not _safe_scopes({scope_name, "*"})
    monkeypatch.setattr(settings, "API_SIGNATURE_REQUIRED_BY_DEFAULT", False)
    monkeypatch.setattr(settings, "DATA_ENCRYPTION_KEY", "synthetic-test-encryption-key-only-12345")
    def no_network(*args, **kwargs):
        raise AssertionError("Developer reads must never access a provider")
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", no_network)
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread":False})
    Base.metadata.create_all(engine)
    loan, borrower, account, funding, settlement, proposer, reviewer = [str(uuid4()) for _ in range(7)]
    tokens = ["ipb_test_" + c * 40 for c in "abcdefg"] + ["ipb_live_" + "h" * 40]
    with Session(engine) as db:
        master, alpha, beta = [Merchant(name=n, slug="developer-"+n.lower()) for n in ("Master","Alpha","Beta")]
        db.add_all([master, alpha, beta]); db.flush()
        master_app = Application(merchant_id=master.id, name="Master test", environment="test")
        app = Application(merchant_id=alpha.id, name="Alpha test", environment="test")
        other_app = Application(merchant_id=alpha.id, name="Other alpha app", environment="test")
        beta_app = Application(merchant_id=beta.id, name="Beta test", environment="test")
        live = Application(merchant_id=alpha.id, name="Alpha live", environment="live")
        db.add_all([master_app,app,other_app,beta_app,live]); db.flush()
        contracts = [TenantMerchantContract(master_merchant_id=master.id,tenant_merchant_id=m.id,
            status="approved",kyc_status="verified",custody_mode="own_shortcode") for m in (alpha,beta)]
        db.add_all(contracts)
        db.add(PlatformMerchantSettings(merchant_id=master.id, active=True))
        save_profile(db, merchant_id=master.id, application_id=master_app.id, environment="sandbox",
            data=ProfileInput(expected_version=0, certificate_id=uuid4(), provider_application_id=uuid4(),
                authentication="digest", digest_secret="private-master-credential", products=["collections"]))
        db.add(IVeriPayfacProfile(application_id=app.id,master_application_id=master_app.id,
            master_profile_version=1,sub_id="TEST-ALPHA",name="Synthetic Alpha",city="Maseru",
            region="Maseru",postal_code="100",address="Synthetic Street",category_code="5311",
            settlement_reference=settlement,funding_reference=funding,state="reviewed",
            proposed_by=proposer,reviewed_by=reviewer))
        db.flush()
        scope=dict(merchant_id=alpha.id,application_id=app.id)
        disbursement.propose(db,**scope,loan_reference=loan,borrower_reference=borrower,
            principal_minor=100025,commission_bps=200,provider_cost_minor=35,actor_id=proposer)
        beneficiary.propose(db,**scope,borrower_reference=borrower,account_reference=account,actor_id=proposer)
        key_specs = [(app,[scope_name]),(other_app,[scope_name]),(beta_app,[scope_name]),
            (app,["payments:collections:test"]),(app,[]),(app,[scope_name,"*"]),
            (live,[scope_name]),(app,[scope_name])]
        keys = [ApiKey(application_id=a.id,prefix=t[:16],secret_hash=sha256_text(t),last4=t[-4:],scopes=scopes)
                for (a,scopes),t in zip(key_specs,tokens)]
        db.add_all(keys);db.flush()
        kid,cid,aid,master_aid = keys[0].id,contracts[0].id,app.id,master_app.id
        db.commit()

    api=FastAPI()
    api.include_router(router,prefix="/api/v1")
    @api.post("/api/v1/payment-intents")
    def forbidden_execution(ctx=Depends(merchant_context)):
        raise AssertionError("Read-only credential reached an execution route")
    @api.get("/api/v1/payments/collections")
    def forbidden_collection(ctx=Depends(merchant_context)):
        raise AssertionError("Read-only credential reached another scope")
    def session():
        with Session(engine) as db:
            yield db
    api.dependency_overrides[get_db]=session
    headers=[{"Authorization":"Bearer "+t} for t in tokens]
    base="/api/v1/payments/payfac"
    loan_url=base+"/disbursements/"+loan
    beneficiary_url=base+"/beneficiaries/"+borrower
    readiness_url=loan_url+"/readiness"
    execution_flags=("bank_accounts_verified","provider_certified","dispatch_enabled",
                     "posting_enabled","execution_authorized","live_enabled")
    with TestClient(api) as client:
        for url in (loan_url,beneficiary_url,readiness_url):
            assert client.get(url).status_code==401
            for i in (3,4,5,6,7):
                assert client.get(url,headers=headers[i]).status_code==403
            for i in (1,2):
                r=client.get(url,headers=headers[i])
                assert r.status_code==404,r.text
                assert r.json()=={"detail":"Scoped synthetic record unavailable"}
            response=client.get(url,headers=headers[0])
            assert response.status_code==200,response.text
            assert response.headers["cache-control"]=="no-store"
            assert response.json()["application_id"]==aid
            assert all(response.json()[k] is False for k in execution_flags)
            for secret in (account,funding,settlement,master_aid,proposer,reviewer,
                           "private-master-credential","master_application_id","funding_reference",
                           "account_reference","CertificateID","TEST-ALPHA"):
                assert secret not in response.text
        instruction=client.get(loan_url,headers=headers[0]).json()
        assert instruction["merchant_id"]==scope["merchant_id"]
        assert instruction["loan_reference"]==loan and instruction["borrower_reference"]==borrower
        assert (instruction["principal_minor"],instruction["borrower_credit_minor"],
                instruction["commission_minor"],instruction["provider_cost_minor"],
                instruction["lender_debit_minor"])==(100025,100025,2001,35,102061)
        assert instruction["state"]=="pending"
        assert client.get(beneficiary_url,headers=headers[0]).json()["state"]=="pending"
        assert client.get(readiness_url,headers=headers[0]).json()["readiness_reason"]=="instruction_not_reviewed"
        assert client.get(base+"/disbursements/"+str(uuid4()),headers=headers[0]).status_code==404
        assert client.get(base+"/disbursements/00000000-0000-0000-0000-000000000000",headers=headers[0]).status_code==404
        assert client.post(loan_url,headers=headers[0],json={
            "confirm_synthetic_only":True,"borrower_reference":borrower,"principal_minor":100025,
            "commission_bps":200,"provider_cost_minor":35}).status_code==403
        assert client.post("/api/v1/payment-intents",headers=headers[0],json={}).status_code==403
        assert client.get("/api/v1/payments/collections",headers=headers[0]).status_code==403
        with Session(engine) as db:
            disbursement.review(db,**scope,loan_reference=loan,actor_id=reviewer);db.commit()
        assert client.get(readiness_url,headers=headers[0]).json()["readiness_reason"]=="beneficiary_not_reviewed"
        with Session(engine) as db:
            beneficiary.review(db,**scope,borrower_reference=borrower,actor_id=reviewer);db.commit()
        ready=client.get(readiness_url,headers=headers[0])
        assert ready.status_code==200,ready.text
        assert ready.json()["rehearsal_ready"] is True and ready.json()["readiness_reason"]=="synthetic_match"
        assert ready.json()["beneficiary_verified"] is False
        assert all(ready.json()[k] is False for k in (*execution_flags,"funds_verified","bank_disbursement_approved"))
        assert account not in ready.text and "beneficiary_account_reference" not in ready.text
        with Session(engine) as db:
            beneficiary.suspend(db,**scope,borrower_reference=borrower,actor_id=reviewer);db.commit()
        assert client.get(beneficiary_url,headers=headers[0]).json()["state"]=="suspended"
        blocked=client.get(readiness_url,headers=headers[0]).json()
        assert not blocked["rehearsal_ready"] and blocked["readiness_reason"]=="beneficiary_not_reviewed"
        with Session(engine) as db:
            db.get(IVeriPayfacProfile,aid).state="suspended";db.commit()
        assert client.get(loan_url,headers=headers[0]).json()["state"]=="reviewed"
        assert client.get(readiness_url,headers=headers[0]).json()["readiness_reason"]=="route_unavailable"
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(IVeriPayfacDisbursement))==1
            assert db.scalar(select(func.count()).select_from(IVeriPayfacBeneficiary))==1
            assert db.scalar(select(func.count()).select_from(PaymentIntent))==0
            assert db.scalar(select(func.count()).select_from(JournalEntry))==0
            db.get(TenantMerchantContract,cid).expires_at=datetime.now(timezone.utc)-timedelta(days=1)
            db.commit()
        assert client.get(loan_url,headers=headers[0]).status_code==403
        with Session(engine) as db:
            db.get(TenantMerchantContract,cid).expires_at=None
            db.get(ApiKey,kid).expires_at=datetime.now(timezone.utc)-timedelta(days=1)
            db.commit()
        assert client.get(loan_url,headers=headers[0]).status_code==401
        with Session(engine) as db:
            db.get(ApiKey,kid).expires_at=None
            db.get(ApiKey,kid).revoked_at=datetime.now(timezone.utc)
            db.commit()
        assert client.get(loan_url,headers=headers[0]).status_code==401
    engine.dispose()


def test_payfac_developer_submission_requires_independent_review(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from fastapi import Depends
    from core.access_control import merchant_context
    from core.security import create_access_token
    from database.models import ApiKey, AuditLog, User, Event, WebhookEndpoint, WebhookDelivery
    from database.models.tenancy import TenantMerchantContract
    from database.models.iveri_payfac import IVeriPayfacBeneficiary, IVeriPayfacDisbursement
    from routers.tenant_credentials import _safe_scopes
    from services.security_service import sha256_text
    from sqlalchemy.exc import IntegrityError
    import routers.iveri_payfac as payfac_api
    import httpx
    import hashlib
    import hmac
    import json
    import time
    from services import payfac_events
    from services.webhooks import deliver_once

    submit_scope = "payments:disbursements:submit:test"
    read_scope = "payments:disbursements:test"
    assert _safe_scopes({submit_scope})
    for scopes in ({submit_scope, read_scope}, {submit_scope, "*"}, {submit_scope, "events:read"}):
        assert not _safe_scopes(scopes)
    monkeypatch.setattr(settings, "API_SIGNATURE_REQUIRED_BY_DEFAULT", False)
    monkeypatch.setattr(settings, "ITHUTE_AUTH_ENABLED", False)
    monkeypatch.setattr(settings, "DATA_ENCRYPTION_KEY", "synthetic-test-encryption-key-only-12345")
    def no_network(*args, **kwargs):
        raise AssertionError("Developer proposals must never access a provider")
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", no_network)
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread":False})
    Base.metadata.create_all(engine)
    loan, borrower, account, proposer, reviewer = [str(uuid4()) for _ in range(5)]
    test_tokens = ["ipb_test_" + c * 40 for c in "abcdefghijk"] + ["ipb_live_" + "l" * 40,
        "ipb_test_" + "m" * 40, "ipb_test_" + "n" * 40]
    with Session(engine) as db:
        master, alpha, beta = [Merchant(name=n, slug="submit-"+n.lower()) for n in ("Master","Alpha","Beta")]
        db.add_all([master,alpha,beta]);db.flush()
        master_app = Application(merchant_id=master.id,name="Master",environment="test")
        app = Application(merchant_id=alpha.id,name="Alpha",environment="test")
        other = Application(merchant_id=alpha.id,name="Other alpha",environment="test")
        beta_app = Application(merchant_id=beta.id,name="Beta",environment="test")
        live = Application(merchant_id=alpha.id,name="Live",environment="live")
        db.add_all([master_app,app,other,beta_app,live]);db.flush()
        contracts = [TenantMerchantContract(master_merchant_id=master.id,tenant_merchant_id=m.id,
            status="approved",kyc_status="verified",custody_mode="own_shortcode") for m in (alpha,beta)]
        db.add_all(contracts)
        db.add(PlatformMerchantSettings(merchant_id=master.id,active=True))
        save_profile(db,merchant_id=master.id,application_id=master_app.id,environment="sandbox",
            data=ProfileInput(expected_version=0,certificate_id=uuid4(),provider_application_id=uuid4(),
                authentication="digest",digest_secret="synthetic-submit-private-secret",products=["collections"]))
        profiles=[]
        for application, suffix in ((app,"ALPHA"),(other,"OTHER"),(beta_app,"BETA")):
            profiles.append(IVeriPayfacProfile(application_id=application.id,master_application_id=master_app.id,
                master_profile_version=1,sub_id="TEST-"+suffix,name="Synthetic "+suffix,city="Maseru",
                region="Maseru",postal_code="100",address="Synthetic Street",category_code="5311",
                settlement_reference=str(uuid4()),funding_reference=str(uuid4()),state="reviewed",
                proposed_by=proposer,reviewed_by=reviewer))
        db.add_all(profiles)
        # A separate read key, another key in the same application for replay,
        # other tenant/application keys and forbidden key types.
        key_specs = [(app,[submit_scope]),(app,[read_scope]),(app,[submit_scope]),
            (other,[submit_scope]),(beta_app,[submit_scope]),(app,["payments:collections:test"]),
            (app,[]),(app,[submit_scope,"*"]),(live,[submit_scope]),(master_app,[submit_scope]),
            (app,[submit_scope,read_scope]),(app,[submit_scope]),
            (other,[read_scope]),(beta_app,[read_scope])]
        keys = [ApiKey(application_id=a.id,prefix=t[:16],secret_hash=sha256_text(t),last4=t[-4:],scopes=s)
                for (a,s),t in zip(key_specs,test_tokens)]
        db.add_all(keys);db.flush()
        kid = keys[0].id
        # A deliberate identity collision demonstrates that even an administrator
        # with the same actor UUID cannot approve a pending proposal.
        db.add_all([
            User(id=kid,email="same-actor@example.invalid",password_hash="unused",role="platform_admin"),
            User(id=reviewer,email="reviewer@example.invalid",password_hash="unused",role="platform_admin"),
            User(id=proposer,email="developer@example.invalid",password_hash="unused",role="developer"),
        ])
        mid, aid, bid, baid, master_aid, cid = alpha.id,app.id,beta.id,beta_app.id,master_app.id,contracts[0].id
        funding, settlement = profiles[0].funding_reference,profiles[0].settlement_reference
        # Existing wildcard subscriber must not receive any rehearsal event.
        endpoint = WebhookEndpoint(application_id=aid, merchant_id=mid, url="https://example.invalid/hook",
            signing_secret_hash="unused", secret_ciphertext="unused", enabled=True, event_types=[])
        unrelated = Event(public_id="evt_Unrelated", application_id=aid, merchant_id=mid,
            event_type="payment.succeeded", data_json={"private": "not-payfac"})
        db.add_all([endpoint, unrelated]); db.flush()
        endpoint_id = endpoint.id
        db.commit()

    api = FastAPI()
    api.include_router(router,prefix="/api/v1")
    @api.post("/api/v1/payment-intents")
    def forbidden_payment(ctx=Depends(merchant_context)):
        raise AssertionError("Submission credential reached execution")
    @api.post("/api/v1/payments/payfac/disbursements/{reference}/review")
    def forbidden_review(reference:str,ctx=Depends(merchant_context)):
        raise AssertionError("Submission credential reached a review route")
    @api.get("/api/v1/developer/events")
    def forbidden_events(ctx=Depends(merchant_context)):
        raise AssertionError("Submission credential reached another API")
    def session():
        with Session(engine) as db:
            yield db
    api.dependency_overrides[get_db] = session
    headers = [{"Authorization":"Bearer "+s} for s in test_tokens]
    admin = {"Authorization":"Bearer "+create_access_token(reviewer)}
    same_actor = {"Authorization":"Bearer "+create_access_token(kid)}
    developer = {"Authorization":"Bearer "+create_access_token(proposer)}
    base = "/api/v1/payments/payfac"
    loan_url = base+"/disbursements/"+loan
    ben_url = base+"/beneficiaries/"+borrower
    events_url = base+"/events"
    admin_base = f"/api/v1/admin/iveri/payfac/merchants/{mid}/applications/{aid}"
    admin_loan = admin_base+"/disbursements/"+loan
    admin_ben = admin_base+"/beneficiaries/"+borrower
    request = dict(confirm_synthetic_only=True,borrower_reference=borrower,principal_minor=100025,
                   commission_bps=200,provider_cost_minor=35)
    ben_request = dict(confirm_synthetic_only=True,account_reference=account)
    flags = ("bank_accounts_verified","provider_certified","dispatch_enabled","posting_enabled",
             "execution_authorized","live_enabled")
    with TestClient(api) as client:
        for url,data in ((loan_url,request),(ben_url,ben_request)):
            assert client.post(url,json=data).status_code==401
            for i in (1,5,6,7,8,10,11):
                assert client.post(url,json=data,headers=headers[i]).status_code==403
            assert client.post(url,json=data,headers=admin).status_code==401
            assert client.post(url,json=data,headers=headers[9]).status_code==409
            assert client.get(url,headers=headers[0]).status_code==403
        assert client.get(loan_url+"/readiness",headers=headers[0]).status_code==403
        assert client.post("/api/v1/payment-intents",json={},headers=headers[0]).status_code==403
        assert client.post(loan_url+"/review",json={},headers=headers[0]).status_code==403
        assert client.get("/api/v1/developer/events",headers=headers[0]).status_code==403
        assert client.get(events_url).status_code==401
        for i in (0,5,6,7,8,9,10,11):
            assert client.get(events_url,headers=headers[i]).status_code==403
        assert client.get(events_url,headers=headers[1]).json()=={
            "items":[], "next_before":None, "webhook_delivery_enabled":False}
        for limit in (0,101):
            assert client.get(events_url,params={"limit":limit},headers=headers[1]).status_code==422

        for invalid in ({"confirm_synthetic_only":False},{"principal_minor":True},{"principal_minor":0},
                        {"commission_bps":10001},{"provider_cost_minor":-1},{"merchant_id":bid},
                        {"application_id":baid},{"funding_reference":funding},{"actor_id":reviewer},
                        {"execution_authorized":True},{"borrower_reference":"00000000-0000-0000-0000-000000000000"}):
            failure = client.post(loan_url,json={**request,**invalid},headers=headers[0])
            assert failure.status_code==422,failure.text
            assert funding not in failure.text and reviewer not in failure.text
        for invalid in ({"confirm_synthetic_only":False},{"account_reference":"00000000-0000-0000-0000-000000000000"},
                        {"account_reference":"12345678901"},{"bank_account":"12345678901"},
                        {"application_id":baid},{"reviewed_by":reviewer}):
            failure = client.post(ben_url,json={**ben_request,**invalid},headers=headers[0])
            assert failure.status_code==422,failure.text
            assert "12345678901" not in failure.text
        assert client.post(loan_url,json={**request,"borrower_reference":funding},headers=headers[0]).status_code==409
        assert client.post(ben_url,json={**ben_request,"account_reference":settlement},headers=headers[0]).status_code==409
        assert client.post(ben_url,json={**ben_request,"account_reference":borrower},headers=headers[0]).status_code==409

        # Audit and proposal are in the same transaction: no unaudited pending row.
        with monkeypatch.context() as patch:
            def fail_audit(*args,**kwargs):
                raise IntegrityError("synthetic audit failure",{},Exception("test"))
            patch.setattr(payfac_api,"write_audit",fail_audit)
            assert client.post(loan_url,json=request,headers=headers[0]).status_code==409
            assert client.post(ben_url,json=ben_request,headers=headers[0]).status_code==409
        assert client.get(loan_url,headers=headers[1]).status_code==404
        assert client.get(ben_url,headers=headers[1]).status_code==404
        with monkeypatch.context() as patch:
            def fail_event(*args,**kwargs):
                raise IntegrityError("synthetic event failure",{},Exception("test"))
            patch.setattr(payfac_events,"record",fail_event)
            assert client.post(loan_url,json=request,headers=headers[0]).status_code==409
            assert client.post(ben_url,json=ben_request,headers=headers[0]).status_code==409
        assert client.get(loan_url,headers=headers[1]).status_code==404
        assert client.get(ben_url,headers=headers[1]).status_code==404
        assert client.get(events_url,headers=headers[1]).json()["items"]==[]

        for url,data in ((loan_url,request),(ben_url,ben_request)):
            created = client.post(url,json=data,headers=headers[0])
            assert created.status_code==201,created.text
            assert created.headers["cache-control"]=="no-store"
            payload=created.json()
            assert payload["application_id"]==aid and payload["state"]=="pending"
            assert all(payload[k] is False for k in flags)
            for secret in (account,funding,settlement,master_aid,kid,reviewer,"TEST-ALPHA",
                           "synthetic-submit-private-secret","funding_reference","account_reference",
                           "master_application_id"):
                assert secret not in created.text
            for h in (headers[0],headers[2]):
                replay=client.post(url,json=data,headers=h)
                assert replay.status_code==200 and replay.json()==payload
            assert client.get(url,headers=headers[1]).json()==payload
        instruction=client.get(loan_url,headers=headers[1]).json()
        assert (instruction["principal_minor"],instruction["borrower_credit_minor"],
                instruction["commission_minor"],instruction["provider_cost_minor"],
                instruction["lender_debit_minor"])==(100025,100025,2001,35,102061)
        assert client.get(loan_url+"/readiness",headers=headers[1]).json()["readiness_reason"]=="instruction_not_reviewed"

        # Frozen details cannot be replaced, even via another key or application.
        assert client.post(loan_url,json={**request,"principal_minor":1},headers=headers[0]).status_code==409
        assert client.post(ben_url,json={**ben_request,"account_reference":str(uuid4())},headers=headers[0]).status_code==409
        assert client.post(loan_url,json=request,headers=headers[3]).status_code==409
        assert client.post(ben_url,json=ben_request,headers=headers[3]).status_code==409
        assert client.post(ben_url,json=ben_request,headers=headers[4]).status_code==409
        # Loan references are merchant-local. Beta can use the same synthetic
        # loan UUID, but only with its own application, company and terms.
        beta_request={**request,"borrower_reference":str(uuid4()),"principal_minor":900}
        other_company=client.post(loan_url,json=beta_request,headers=headers[4])
        assert other_company.status_code==201,other_company.text
        assert other_company.json()["merchant_id"]==bid and other_company.json()["application_id"]==baid
        assert client.get(loan_url,headers=headers[1]).json()==instruction

        for url in (admin_loan+"/review",admin_ben+"/review"):
            assert client.post(url,headers=headers[0]).status_code==401
            assert client.post(url,headers=developer).status_code==403
            assert client.post(url,headers=same_actor).status_code==409
        assert client.post(admin_loan+"/review",headers=admin).status_code==200
        assert client.get(loan_url+"/readiness",headers=headers[1]).json()["readiness_reason"]=="beneficiary_not_reviewed"
        assert client.post(admin_ben+"/review",headers=admin).status_code==200
        ready=client.get(loan_url+"/readiness",headers=headers[1]).json()
        assert ready["rehearsal_ready"] is True
        assert all(ready[k] is False for k in (*flags,"funds_verified","beneficiary_verified","bank_disbursement_approved"))
        assert client.post(loan_url,json=request,headers=headers[0]).json()["state"]=="reviewed"
        assert client.post(ben_url,json=ben_request,headers=headers[0]).json()["state"]=="reviewed"
        assert client.post(admin_ben+"/suspend",headers=admin).status_code==200
        assert client.post(ben_url,json=ben_request,headers=headers[0]).status_code==409
        assert client.get(loan_url+"/readiness",headers=headers[1]).json()["rehearsal_ready"] is False

        # All five transitions appear exactly once even after retries and reads.
        response=client.get(events_url,headers=headers[1])
        assert response.status_code==200 and response.headers["cache-control"]=="no-store"
        history=response.json()
        assert history["next_before"] is None and history["webhook_delivery_enabled"] is False
        events=history["items"]
        assert len(events)==5 and len({e["id"] for e in events})==5
        assert {e["type"] for e in events}==set(payfac_events.EVENT_TYPES.values())
        for event in events:
            assert set(event)=={"id","type","created_at","data"}
            data=event["data"]
            assert data["application_id"]==aid and data["borrower_reference"]==borrower
            assert data["schema_version"]==1 and data["source"]=="sandbox_rehearsal"
            assert all(data[k] is False for k in flags)
            assert data["state"] in ("pending","reviewed","suspended")
            if ".disbursement." in event["type"]:
                assert data["loan_reference"]==loan
            else:
                assert "loan_reference" not in data
        for secret in (account,funding,settlement,master_aid,kid,reviewer,"TEST-ALPHA",
                       "synthetic-submit-private-secret","funding_reference","account_reference",
                       "master_application_id","not-payfac"):
            assert secret not in response.text
        # Bound and paginate without repeats, including equal timestamp tie-breaks.
        with Session(engine) as db:
            same_time=datetime.now(timezone.utc)
            for event in db.scalars(select(Event).where(Event.event_type.like("payfac.rehearsal.%"))):
                event.created_at=same_time
            db.commit()
        paginated=[]
        before=None
        for _ in range(3):
            params={"limit":2}
            if before:
                params["before"]=before
            page=client.get(events_url,params=params,headers=headers[1]).json()
            paginated.extend(page["items"]);before=page["next_before"]
        assert before is None and len(paginated)==5
        assert {e["id"] for e in paginated}=={e["id"] for e in events}
        assert client.get(events_url,headers=headers[12]).json()["items"]==[]
        beta_events=client.get(events_url,headers=headers[13]).json()["items"]
        assert len(beta_events)==1 and beta_events[0]["data"]["application_id"]==baid
        assert client.get(events_url,params={"before":beta_events[0]["id"]},headers=headers[1]).status_code==404
        assert client.get(events_url,params={"before":"evt_Unrelated"},headers=headers[1]).status_code==404
        preview_url=events_url+"/"+paginated[0]["id"]+"/webhook-preview"
        preview=client.get(preview_url,headers=headers[1])
        assert preview.status_code==200 and preview.headers["cache-control"]=="no-store"
        fixture=preview.json()
        assert fixture["mode"]=="offline_fixture" and fixture["webhook_delivery_enabled"] is False
        assert json.loads(fixture["body"])==paginated[0]
        signature=fixture["headers"]["X-IPB-Signature"]
        timestamp,digest=signature.split(",")
        integer_timestamp=int(timestamp.removeprefix("t="))
        assert abs(time.time()-integer_timestamp)<60
        expected=hmac.new(b"payfac-offline-rehearsal-v1",
            (str(integer_timestamp)+"."+fixture["body"]).encode(),hashlib.sha256).hexdigest()
        assert hmac.compare_digest(digest,"v1="+expected)
        assert fixture["headers"]["X-IPB-Event-ID"]==paginated[0]["id"]
        from scripts.payfac_developer_smoke import verify_preview
        assert verify_preview(fixture)==paginated[0]
        with pytest.raises(ValueError):
            verify_preview({**fixture,"body":fixture["body"]+" "})
        for i in (12,13):
            assert client.get(preview_url,headers=headers[i]).status_code==404
        assert client.get(preview_url,headers=headers[0]).status_code==403
        assert client.get(events_url+"/evt_Unrelated/webhook-preview",headers=headers[1]).status_code==404
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(WebhookDelivery))==0
            # Defense in depth: even an incorrectly queued row cannot transmit.
            row=db.scalar(select(Event).where(Event.public_id==paginated[0]["id"]))
            delivery=WebhookDelivery(event_id=row.id,webhook_endpoint_id=endpoint_id,status="pending")
            db.add(delivery);db.flush()
            assert deliver_once(db,delivery).status=="cancelled"
            assert delivery.attempt_count==0

        new_loan=base+"/disbursements/"+str(uuid4())
        new_ben=base+"/beneficiaries/"+str(uuid4())
        new_ben_request={**ben_request,"account_reference":str(uuid4())}
        with Session(engine) as db:
            db.get(TenantMerchantContract,cid).expires_at=datetime.now(timezone.utc)-timedelta(days=1)
            db.commit()
        assert client.post(new_loan,json=request,headers=headers[0]).status_code==403
        assert client.post(new_ben,json=new_ben_request,headers=headers[0]).status_code==403
        assert client.get(events_url,headers=headers[1]).status_code==403
        with Session(engine) as db:
            db.get(TenantMerchantContract,cid).expires_at=None
            db.get(ApiKey,kid).expires_at=datetime.now(timezone.utc)-timedelta(days=1)
            db.commit()
        assert client.post(new_loan,json=request,headers=headers[0]).status_code==401
        with Session(engine) as db:
            db.get(ApiKey,kid).expires_at=None
            db.get(ApiKey,kid).revoked_at=datetime.now(timezone.utc)
            db.commit()
        assert client.post(new_ben,json=new_ben_request,headers=headers[0]).status_code==401
        with Session(engine) as db:
            db.get(IVeriPayfacProfile,aid).state="suspended";db.commit()
        assert client.post(new_loan,json=request,headers=headers[2]).status_code==409
        assert client.post(new_ben,json=new_ben_request,headers=headers[2]).status_code==409
        with Session(engine) as db:
            db.get(Application,aid).status="inactive";db.commit()
        assert client.post(new_loan,json=request,headers=headers[2]).status_code==401

    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(IVeriPayfacDisbursement))==2
        assert db.scalar(select(func.count()).select_from(IVeriPayfacBeneficiary))==1
        assert db.scalar(select(func.count()).select_from(Event).where(
            Event.event_type.like("payfac.rehearsal.%")))==6
        assert db.scalar(select(func.count()).select_from(PaymentIntent))==0
        assert db.scalar(select(func.count()).select_from(JournalEntry))==0
        assert db.get(IVeriPayfacDisbursement,(mid,loan)).proposed_by==kid
        assert db.get(IVeriPayfacBeneficiary,(aid,borrower)).proposed_by==kid
        audits=db.scalars(select(AuditLog).where(AuditLog.actor_type=="api_key",
            AuditLog.merchant_id==mid)).all()
        assert len(audits)==2
        assert {a.action for a in audits}=={"iveri.payfac.disbursement_proposed","iveri.payfac.beneficiary_proposed"}
        assert {a.resource_id for a in audits}=={loan,borrower}
        for a in audits:
            assert a.actor_id==kid
            assert a.metadata_json=={"application_id":aid,"state":"pending","source":"developer_rehearsal","execution_authorized":False}
    engine.dispose()


def test_payfac_admin_developer_credential_lifecycle(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from core.security import create_access_token
    from database.models import ApiKey, AuditLog, User, TenantMerchantContract
    from services.security_service import sha256_text
    from services import payfac_developer_credentials as creds
    from scripts.payfac_developer_smoke import signed_headers, sandbox_origin
    import httpx

    monkeypatch.setattr(settings, "DATA_ENCRYPTION_KEY", "synthetic-test-encryption-key-only-12345")
    monkeypatch.setattr(settings, "ITHUTE_AUTH_ENABLED", False)
    monkeypatch.setattr(settings, "API_SIGNATURE_REQUIRED_BY_DEFAULT", True)
    monkeypatch.setattr(settings, "REDIS_URL", "")
    def no_network(*args, **kwargs):
        raise AssertionError("Credential management cannot access a provider")
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", no_network)
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread":False})
    Base.metadata.create_all(engine)
    proposer, reviewer, operator = [str(uuid4()) for _ in range(3)]
    with Session(engine) as db:
        master, alpha, beta = [Merchant(name=n, slug="keys-"+n.lower()) for n in ("Master","Alpha","Beta")]
        db.add_all([master,alpha,beta]);db.flush()
        master_app, app, other, live = [
            Application(merchant_id=m.id,name=n,environment=e)
            for m,n,e in ((master,"Master","test"),(alpha,"Alpha","test"),(beta,"Beta","test"),(alpha,"Live","live"))]
        db.add_all([master_app,app,other,live]);db.flush()
        contract=TenantMerchantContract(master_merchant_id=master.id,tenant_merchant_id=alpha.id,
            status="approved",kyc_status="verified",custody_mode="own_shortcode")
        db.add_all([contract,PlatformMerchantSettings(merchant_id=master.id,active=True)])
        save_profile(db,merchant_id=master.id,application_id=master_app.id,environment="sandbox",
            data=ProfileInput(expected_version=0,certificate_id=uuid4(),provider_application_id=uuid4(),
                authentication="digest",digest_secret="synthetic-private-secret",products=["collections"]))
        for a,suffix in ((app,"ALPHA"),(other,"BETA")):
            db.add(IVeriPayfacProfile(application_id=a.id,master_application_id=master_app.id,
                master_profile_version=1,sub_id="TEST-"+suffix,name="Synthetic "+suffix,city="Maseru",
                region="Maseru",postal_code="100",address="Synthetic Street",category_code="5311",
                settlement_reference=str(uuid4()),funding_reference=str(uuid4()),state="reviewed",
                proposed_by=proposer,reviewed_by=reviewer))
        db.add_all([User(id=reviewer,email="key-admin@example.invalid",password_hash="unused",role="platform_admin"),
            User(id=operator,email="key-operator@example.invalid",password_hash="unused",role="developer")])
        old=ApiKey(application_id=app.id,name="Unrelated",prefix="ipb_test_other",last4="xxxx",
            secret_hash=sha256_text("unrelated"),scopes=["events:read"])
        db.add(old);db.flush()
        mid,aid,bid,baid,liveid,cid,unrelated=alpha.id,app.id,beta.id,other.id,live.id,contract.id,old.id
        db.commit()

    api=FastAPI();api.include_router(router,prefix="/api/v1")
    def session():
        with Session(engine) as db: yield db
    api.dependency_overrides[get_db]=session
    admin={"Authorization":"Bearer "+create_access_token(reviewer)}
    dev={"Authorization":"Bearer "+create_access_token(operator)}
    base=f"/api/v1/admin/iveri/payfac/merchants/{mid}/applications/{aid}/developer-credentials"
    beta_base=f"/api/v1/admin/iveri/payfac/merchants/{bid}/applications/{baid}/developer-credentials"
    read_scope,submit_scope="payments:disbursements:test","payments:disbursements:submit:test"
    data={"name":"LoanHub read","scope":read_scope,"validity_days":7}
    events="/api/v1/payments/payfac/events"
    assert sandbox_origin("http://127.0.0.1:8001/")=="http://127.0.0.1:8001"
    for bad in ("http://example.invalid","https://user:secret@example.invalid","https://example.invalid/path"):
        with pytest.raises(ValueError): sandbox_origin(bad)
    with TestClient(api) as client:
        assert client.get(base).status_code==401
        assert client.get(base,headers=dev).status_code==403
        assert client.post(base,json=data,headers=dev).status_code==403
        assert client.get(base,headers=admin).json()["credentials"]==[]
        assert client.get(base.replace(aid,baid),headers=admin).status_code==404
        assert client.post(base.replace(aid,liveid),json=data,headers=admin).status_code==404
        for invalid in ({"scope":"*"},{"scope":"payments:collections:test"},{"validity_days":True},
                        {"validity_days":91},{"scopes":[read_scope,submit_scope]},{"live_enabled":True}):
            assert client.post(base,json={**data,**invalid},headers=admin).status_code==422
        issued=client.post(base,json=data,headers=admin)
        assert issued.status_code==201,issued.text
        assert issued.headers["cache-control"]=="no-store"
        result=issued.json();secret=result["secret"];key=result["credential"];key_id=key["id"]
        assert result["merchant_id"]==mid and result["application_id"]==aid
        assert result["environment"]=="test" and result["dispatch_enabled"] is False and result["live_enabled"] is False
        assert key["scopes"]==[read_scope] and key["revoked"] is False
        listed=client.get(base,headers=admin)
        assert listed.json()["credentials"]==[key]
        assert secret not in listed.text and "secret_hash" not in listed.text
        with Session(engine) as db:
            persisted=db.get(ApiKey,key_id)
            assert persisted.secret_hash==sha256_text(secret)
            assert persisted.expires_at.replace(tzinfo=timezone.utc)>datetime.now(timezone.utc)+timedelta(days=6)
        assert client.get(events,headers=signed_headers(secret,"GET",events)).status_code==200
        assert client.get(events,headers={"Authorization":"Bearer "+secret}).status_code==401
        submit=client.post(base,json={"name":"LoanHub submit","scope":submit_scope},headers=admin)
        assert submit.status_code==201,submit.text
        submit_secret=submit.json()["secret"];submit_id=submit.json()["credential"]["id"]
        assert client.get(events,headers=signed_headers(submit_secret,"GET",events)).status_code==403
        assert client.post(beta_base+"/"+key_id+"/rotate",headers=admin).status_code==404
        assert client.post(beta_base+"/"+key_id+"/revoke",headers=admin).status_code==404
        assert client.post(base+"/"+unrelated+"/revoke",headers=admin).status_code==404
        assert client.get(beta_base,headers=admin).json()["credentials"]==[]
        rotated=client.post(base+"/"+key_id+"/rotate",headers=admin)
        assert rotated.status_code==201,rotated.text
        replacement=rotated.json();replacement_secret=replacement["secret"];replacement_id=replacement["credential"]["id"]
        assert replacement["replaced_key_id"]==key_id and replacement["credential"]["scopes"]==[read_scope]
        assert client.get(events,headers=signed_headers(secret,"GET",events)).status_code==401
        assert client.get(events,headers=signed_headers(replacement_secret,"GET",events)).status_code==200
        assert client.post(base+"/"+key_id+"/rotate",headers=admin).status_code==409
        with Session(engine) as db:
            db.get(TenantMerchantContract,cid).expires_at=datetime.now(timezone.utc)-timedelta(days=1);db.commit()
        assert client.post(base,json=data,headers=admin).status_code==409
        assert client.post(base+"/"+replacement_id+"/rotate",headers=admin).status_code==409
        with Session(engine) as db:
            db.get(TenantMerchantContract,cid).expires_at=None
            db.get(IVeriPayfacProfile,aid).state="suspended";db.commit()
        assert client.post(base,json=data,headers=admin).status_code==409
        assert client.post(base+"/"+replacement_id+"/rotate",headers=admin).status_code==409
        revoked=client.post(base+"/"+replacement_id+"/revoke",headers=admin)
        assert revoked.status_code==200 and revoked.json()["credential"]["revoked"] is True
        assert client.post(base+"/"+replacement_id+"/revoke",headers=admin).status_code==200
        assert client.get(events,headers=signed_headers(replacement_secret,"GET",events)).status_code==401
        assert client.post(base+"/"+submit_id+"/revoke",headers=admin).status_code==200
        with Session(engine) as db:
            rows=db.scalars(select(AuditLog).where(AuditLog.action.like("iveri.payfac.credential_%"))).all()
            assert len(rows)==5
            for audit in rows:
                assert audit.actor_id==reviewer and audit.merchant_id==mid
                assert secret not in str(audit.metadata_json) and replacement_secret not in str(audit.metadata_json)
            assert db.scalar(select(func.count()).select_from(PaymentIntent))==0
            assert db.scalar(select(func.count()).select_from(JournalEntry))==0
    engine.dispose()


def test_payfac_account_role_collisions_rejected_in_reverse_registration_order(monkeypatch):
    monkeypatch.setattr(settings, "DATA_ENCRYPTION_KEY", "synthetic-test-encryption-key-only-12345")
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        merchants = [Merchant(name=n, slug=n.lower()) for n in ("Master", "Alpha", "Beta")]
        db.add_all(merchants)
        db.flush()
        apps = [Application(merchant_id=m.id, name="Test", environment="test") for m in merchants]
        db.add_all(apps)
        db.flush()
        mids, aids = [m.id for m in merchants], [a.id for a in apps]
        db.add(PlatformMerchantSettings(merchant_id=mids[0], active=True))
        save_profile(db, merchant_id=mids[0], application_id=aids[0], environment="sandbox",
                     data=ProfileInput(expected_version=0, certificate_id=uuid4(),
                         provider_application_id=uuid4(), authentication="digest",
                         digest_secret="synthetic-private-secret", products=["collections"]))
        db.commit()
    api = FastAPI()
    api.include_router(router)
    def session():
        with Session(engine) as db:
            yield db
    actor = SimpleNamespace(id=str(uuid4()), role="platform_admin")
    api.dependency_overrides[get_db] = session
    api.dependency_overrides[get_current_active_user] = lambda: actor
    def path(i):
        return f"/admin/iveri/payfac/merchants/{mids[i]}/applications/{aids[i]}"
    def terms(sub):
        return dict(master_application_id=aids[0], sub_id=sub, name="Synthetic lender",
                    city="Maseru", region="Maseru", postal_code="100", address="Synthetic Street",
                    category_code="5311", settlement_reference=str(uuid4()), funding_reference=str(uuid4()))
    alpha, beta, master = path(1), path(2), path(0)
    borrower, beneficiary_borrower, beneficiary_account = (str(uuid4()) for _ in range(3))
    loan = alpha + "/disbursements/" + str(uuid4())
    beneficiary = alpha + "/beneficiaries/" + beneficiary_borrower
    commission = master + "/commission-destination"
    confirmation = dict(confirm_synthetic_only=True)
    with TestClient(api) as client:
        assert client.post(alpha, json=terms("TEST-ALPHA")).status_code == 201
        actor.id = str(uuid4())
        assert client.post(alpha + "/review").status_code == 200
        assert client.post(loan, json={**confirmation, "borrower_reference": borrower,
            "principal_minor": 20000, "commission_bps": 200, "provider_cost_minor": 35}).status_code == 201
        assert client.post(beneficiary, json={**confirmation,
            "account_reference": beneficiary_account}).status_code == 201
        # Pending beneficiary and disbursement references reserve their role.
        original_loan = client.get(loan).json()
        original_beneficiary = client.get(beneficiary).json()
        beta_terms = terms("TEST-BETA")
        for reserved in (borrower, beneficiary_borrower, beneficiary_account):
            for field in ("settlement_reference", "funding_reference"):
                rejected = client.post(beta, json={**beta_terms, field: reserved})
                assert rejected.status_code == 409, rejected.text
                assert reserved not in rejected.text
                assert client.get(beta).status_code == 404
            rejected = client.post(commission, json={**confirmation, "account_reference": reserved})
            assert rejected.status_code == 409, rejected.text
            assert reserved not in rejected.text
            assert client.get(commission).status_code == 404
        assert client.get(loan).json() == original_loan
        assert client.get(beneficiary).json() == original_beneficiary
        # Suspension does not release an identity for use as a company account.
        assert client.post(beneficiary + "/suspend").status_code == 200
        for reserved in (beneficiary_borrower, beneficiary_account):
            assert client.post(beta, json={**beta_terms, "funding_reference": reserved}).status_code == 409
            assert client.post(commission, json={**confirmation, "account_reference": reserved}).status_code == 409
        assert client.post(beta, json=beta_terms).status_code == 201
        assert client.post(commission, json={**confirmation, "account_reference": str(uuid4())}).status_code == 201
        assert client.get(loan).json() == original_loan
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(JournalEntry)) == 0
        assert db.scalar(select(func.count()).select_from(PaymentIntent)) == 0
    engine.dispose()
