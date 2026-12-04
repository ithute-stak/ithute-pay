from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from database.base import Base
from database.models import Merchant, Application, TenantMerchantContract, TenantUserMembership
from database.session import get_db
from core.access_control import get_current_active_user
from providers.iveri.draft_service import create_draft
from providers.iveri.pricing_store import freeze_fixture
from routers.iveri_commissions import router


def test_commission_preview_access_and_export():
    engine=create_engine("sqlite://",poolclass=StaticPool,connect_args={"check_same_thread":False})
    Base.metadata.create_all(engine)
    actor=SimpleNamespace(id="11111111-1111-4111-8111-111111111111",role="developer")
    with Session(engine) as db:
        master=Merchant(name="Master",slug="commissions-master")
        tenant=Merchant(name="Tenant",slug="commissions-tenant")
        other=Merchant(name="Other",slug="commissions-other")
        db.add_all([master,tenant,other]);db.flush()
        app=Application(merchant_id=tenant.id,name="Test",environment="test")
        foreign=Application(merchant_id=other.id,name="Foreign",environment="test")
        live=Application(merchant_id=tenant.id,name="Live",environment="live")
        db.add_all([app,foreign,live]);db.flush()
        db.add(TenantMerchantContract(master_merchant_id=master.id,tenant_merchant_id=tenant.id,
            status="approved",kyc_status="verified",custody_mode="own_shortcode"))
        membership=TenantUserMembership(user_id=actor.id,merchant_id=tenant.id,role="finance")
        db.add(membership);db.flush()
        scope=dict(merchant_id=tenant.id,application_id=app.id)
        stamp=datetime(2026,12,3,22,0,tzinfo=timezone.utc)
        draft=create_draft(db,**scope,key="quote",reference="quote",amount=Decimal("2000"))
        fee=freeze_fixture(db,**scope,draft_id=draft.id,provider_cost=Decimal("10"),as_of=stamp)
        fee.created_at=stamp
        mid,aid,fid,lid,memberid=tenant.id,app.id,foreign.id,live.id,membership.id
        db.commit()
    api=FastAPI()
    api.include_router(router,prefix="/api/v1")
    def session():
        with Session(engine) as db:
            yield db
    api.dependency_overrides[get_db]=session
    api.dependency_overrides[get_current_active_user]=lambda:actor
    path=f"/api/v1/tenant-portal/merchants/{mid}/applications/{aid}/iveri/commission-statement"
    params={"starts_on":"2026-12-04","ends_on":"2026-12-04"}
    with TestClient(api) as client:
        response=client.get(path,params=params)
        assert response.status_code==200,response.text
        data=response.json()
        assert data["quoted_count"]==1 and data["billable_minor"]==0
        assert data["recognized_revenue_minor"]==0 and not data["invoice_issued"]
        assert response.headers["cache-control"]=="no-store"
        exported=client.get(path,params={**params,"output":"csv"})
        assert exported.status_code==200,exported.text
        assert exported.headers["content-type"].startswith("text/csv")
        assert "attachment" in exported.headers["content-disposition"]
        assert "NOT AN INVOICE" in exported.text and "2000.00,10.00,20.00,false" in exported.text
        assert client.get(path.replace(aid,fid),params=params).status_code==404
        assert client.get(path.replace(aid,lid),params=params).status_code==404
        assert client.get(path,params={**params,"starts_on":"2026-01-01"}).status_code==422
        admin=path.replace("/tenant-portal/","/admin/")
        assert client.get(admin,params=params).status_code==403
        actor.role="platform_admin"
        assert client.get(admin,params=params).status_code==200
        with Session(engine) as db:
            db.get(TenantUserMembership,memberid).role="viewer"
            db.commit()
        assert client.get(path,params=params).status_code==403
        assert client.get(path,params={**params,"output":"csv"}).status_code==403
    engine.dispose()
