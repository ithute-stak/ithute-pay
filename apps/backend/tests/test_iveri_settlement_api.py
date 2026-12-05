from types import SimpleNamespace
from fastapi import FastAPI, Depends
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from database.base import Base
from database.config.config import settings
from database.models import Merchant, Application, ApiKey, AuditLog, JournalEntry, PaymentIntent
from database.models.tenancy import TenantMerchantContract
from database.session import get_db
from core.access_control import merchant_context, get_current_active_user
from services.security_service import sha256_text
from routers.iveri_settlements import router

SCOPE="payments:settlements:test"


def test_settlement_api(monkeypatch):
    monkeypatch.setattr(settings,"API_SIGNATURE_REQUIRED_BY_DEFAULT",False)
    engine=create_engine("sqlite://",poolclass=StaticPool,connect_args={"check_same_thread":False})
    Base.metadata.create_all(engine)
    tokens=["ipb_test_"+c*40 for c in ("a","b","c")]
    with Session(engine) as db:
        master=Merchant(name="Master",slug="settlement-master")
        tenant=Merchant(name="Tenant",slug="settlement-tenant")
        db.add_all([master,tenant]);db.flush()
        apps=[Application(merchant_id=tenant.id,name=str(i),environment="test") for i in range(3)]
        db.add_all(apps);db.flush()
        db.add(TenantMerchantContract(master_merchant_id=master.id,tenant_merchant_id=tenant.id,
            status="approved",kyc_status="verified",custody_mode="own_shortcode"))
        for i,(app,token) in enumerate(zip(apps,tokens)):
            db.add(ApiKey(application_id=app.id,prefix=token[:16],secret_hash=sha256_text(token),
                last4=token[-4:],scopes=[SCOPE] if i<2 else ["payments:pos:test"]))
        mid,aid=tenant.id,apps[0].id
        db.commit()
    api=FastAPI()
    api.include_router(router,prefix="/api/v1")
    @api.post("/api/v1/payment-intents")
    def execution(ctx=Depends(merchant_context)):
        raise AssertionError("Settlement key reached execution")
    def session():
        with Session(engine) as db:
            yield db
    actor=SimpleNamespace(id="11111111-1111-4111-8111-111111111111",role="developer")
    api.dependency_overrides[get_db]=session
    api.dependency_overrides[get_current_active_user]=lambda:actor
    admin=f"/api/v1/admin/iveri/merchants/{mid}/applications/{aid}/settlement-cases"
    url="/api/v1/payments/settlement-cases"
    headers=[{"Authorization":"Bearer "+t} for t in tokens]
    row={"recon_reference":"00000001","gross_minor":200000,"provider_cost_minor":3000}
    data={"acquirer":"Nedbank-fixture","merchant_usn":"000001","cycle":"00001",
          "expected":[row],"reported":[row],"deposits":[{"deposit_reference":"fixture","amount_minor":196900}]}
    with TestClient(api) as client:
        assert client.post(admin,json=data).status_code==403
        preview_url=admin+"/csv-preview"
        header="acquirer,merchant_usn,cycle,deposit_reference,amount_minor,currency\n"
        csv_data={k:v for k,v in data.items() if k!="deposits"}
        csv_data["bank_csv"]=header+"Nedbank-fixture,000001,00001,fixture,197000,LSL\n"
        assert client.post(preview_url,json=csv_data).status_code==403
        actor.role="platform_admin"
        preview=client.post(preview_url,json=csv_data)
        assert preview.status_code==200,preview.text
        result=preview.json()
        assert result["outcome"]=="matched_fixture"
        assert result["bank_total_minor"]==197000 and result["bank_difference_minor"]==0
        assert result["deposit_count"]==1 and len(result["evidence_sha256"])==64
        for flag in ("bank_authenticated","persisted","settlement_verified","posting_enabled","execution_authorized"):
            assert result[flag] is False
        assert client.get(admin).json()==[]
        for invalid in (
            header+"Nedbank-fixture,000001,00001,fixture,1970.00,LSL\n",
            header+"Nedbank-fixture,000002,00001,fixture,197000,LSL\n",
            header+"Nedbank-fixture,000001,00001,fixture,197000,ZAR\n",
            header+"Nedbank-fixture,000001,00001,fixture,197000,LSL\n"*2,
            header+"Nedbank-fixture,000001,00001,fixture,197000,LSL,extra\n",
            header+"Nedbank-fixture,000001,00001,fixture,197000,LSL\n"*1001,
            "wrong,header\n",
        ):
            assert client.post(preview_url,json={**csv_data,"bank_csv":invalid}).status_code==409
        mismatch=client.post(preview_url,json={**csv_data,"bank_csv":header+"Nedbank-fixture,000001,00001,fixture,196900,LSL\n"}).json()
        assert mismatch["bank_difference_minor"]==-100 and mismatch["outcome"]=="review_required"
        empty=client.post(preview_url,json={**csv_data,"bank_csv":header}).json()
        assert "missing_bank_evidence" in empty["reasons"]
        assert client.get(admin).json()==[]
        created=client.post(admin,json=data)
        assert created.status_code==200,created.text
        case=created.json()
        assert case["bank_difference_minor"]==-100
        assert client.post(admin,json=data).json()==case
        assert client.get(url).status_code==401
        assert client.get(url,headers=headers[0]).json()==[case]
        assert client.get(url,headers=headers[1]).json()==[]
        assert client.get(url,headers=headers[2]).status_code==403
        path=url+"/"+case["id"]
        assert client.get(path,headers=headers[0]).json()==case
        assert client.get(path,headers=headers[1]).status_code==404
        assert client.post("/api/v1/payment-intents",headers=headers[0]).status_code==403
        review=admin+"/"+case["id"]+"/review"
        assert client.post(review,json={"version":0,"accept":True}).status_code==409
        actor.id="22222222-2222-4222-8222-222222222222"
        result=client.post(review,json={"version":0,"accept":True})
        assert result.status_code==200,result.text
        assert result.json()["state"]=="reviewed"
        assert not result.json()["posting_enabled"] and not result.json()["settlement_verified"]
        assert client.post(review,json={"version":0,"accept":True}).status_code==409
        assert client.get(path,headers=headers[0]).json()["version"]==1
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(AuditLog))>=2
            assert db.scalar(select(func.count()).select_from(JournalEntry))==0
            assert db.scalar(select(func.count()).select_from(PaymentIntent))==0
    engine.dispose()
