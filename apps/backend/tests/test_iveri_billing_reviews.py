from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from database.base import Base
from database.models import Merchant, Application, AuditLog, JournalEntry, PaymentIntent
from database.models.iveri_billing import IVeriBillingReview
from database.session import get_db
from core.access_control import get_current_active_user
from providers.iveri.draft_service import create_draft
from providers.iveri.pricing_store import freeze_fixture
from routers.iveri_billing import router


def test_billing_review_api():
    engine=create_engine("sqlite://",poolclass=StaticPool,connect_args={"check_same_thread":False})
    Base.metadata.create_all(engine)
    actor=SimpleNamespace(id="11111111-1111-4111-8111-111111111111",role="developer")
    with Session(engine) as db:
        m=Merchant(name="Billing review",slug="billing-review-fixture")
        db.add(m);db.flush()
        a=Application(merchant_id=m.id,name="Test",environment="test")
        b=Application(merchant_id=m.id,name="Other",environment="test")
        db.add_all([a,b]);db.flush()
        mid,aid,bid=m.id,a.id,b.id
        scope=dict(merchant_id=mid,application_id=aid)
        stamp=datetime(2020,2,10,tzinfo=timezone.utc)
        draft=create_draft(db,**scope,key="one",reference="one",amount=Decimal("2000"))
        fee=freeze_fixture(db,**scope,draft_id=draft.id,provider_cost=Decimal("10"),as_of=stamp)
        fee.created_at=stamp
        did=draft.id
        db.commit()
    api=FastAPI()
    api.include_router(router,prefix="/api/v1")
    def session():
        with Session(engine) as db:
            yield db
    api.dependency_overrides[get_db]=session
    api.dependency_overrides[get_current_active_user]=lambda:actor
    path=f"/api/v1/admin/iveri/merchants/{mid}/applications/{aid}/billing-previews"
    with TestClient(api) as client:
        assert client.get(path).status_code==403
        actor.role="platform_admin"
        created=client.post(path,json={"month":"2020-02-01"})
        assert created.status_code==200,created.text
        preview=created.json()
        detail=path+"/"+preview["id"]
        assert client.get(detail.replace(aid,bid)).status_code==404
        assert client.post(detail+"/review",json={"version":0,"reason":"evidence_matched"}).status_code==409
        submitted=client.post(detail+"/submit")
        assert submitted.status_code==200,submitted.text
        assert submitted.json()["state"]=="submitted"
        assert client.post(detail+"/submit").json()==submitted.json()
        assert client.post(detail+"/review",json={"version":0,"reason":"evidence_matched"}).status_code==409
        actor.id="22222222-2222-4222-8222-222222222222"
        assert client.post(detail+"/submit").status_code==409
        assert client.post(detail+"/review",json={"version":0,"reason":"history_changed"}).status_code==409
        from database.models.iveri import IVeriTransactionDraft
        with Session(engine) as db:
            db.get(IVeriTransactionDraft,did).state="cancelled"
            db.commit()
        assert client.post(detail+"/review",json={"version":0,"reason":"evidence_matched"}).status_code==409
        rejected=client.post(detail+"/review",json={"version":0,"reason":"history_changed"})
        assert rejected.status_code==200,rejected.text
        assert rejected.json()["state"]=="rejected"
        assert rejected.json()["invoice_issued"] is False
        assert client.post(detail+"/review",json={"version":0,"reason":"history_changed"}).status_code==409
        result=client.get(detail).json()
        assert result["review"]["decision_reason"]=="history_changed"
        assert result["statement"]["lines"][0]["state"]=="draft"
        assert result["billable_minor"]==0
        # A different closed month can complete an independent review.
        second=client.post(path,json={"month":"2020-03-01"})
        assert second.status_code==200,second.text
        second_path=path+"/"+second.json()["id"]
        assert client.post(second_path+"/submit").status_code==200
        actor.id="11111111-1111-4111-8111-111111111111"
        matched=client.post(second_path+"/review",json={"version":0,"reason":"evidence_matched"})
        assert matched.status_code==200,matched.text
        assert matched.json()["state"]=="reviewed" and not matched.json()["posting_enabled"]
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(IVeriBillingReview))==2
            assert db.scalar(select(func.count()).select_from(AuditLog))>=6
            assert db.scalar(select(func.count()).select_from(JournalEntry))==0
            assert db.scalar(select(func.count()).select_from(PaymentIntent))==0
    engine.dispose()
