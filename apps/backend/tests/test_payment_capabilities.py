from datetime import datetime, timezone, timedelta
from fastapi import FastAPI, Depends
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from database.base import Base
from database.config.config import settings
from database.models import Merchant, Application, ApiKey, ProviderConfiguration
from database.models.tenancy import TenantMerchantContract
from database.session import get_db
from core.access_control import merchant_context
from services.security_service import sha256_text
from providers.iveri.credential_binding import seal_credentials
from providers.iveri.authentication import DigestCredentials
from providers.iveri.config import IVeriTestConfig
from routers.payment_capabilities import router

SCOPE = "payments:capabilities:read"


def test_real_discovery_authentication(monkeypatch):
    monkeypatch.setattr(settings,"API_SIGNATURE_REQUIRED_BY_DEFAULT",False)
    monkeypatch.setattr(settings,"DATA_ENCRYPTION_KEY","synthetic-test-encryption-key-only-12345")
    engine=create_engine("sqlite://",poolclass=StaticPool,connect_args={"check_same_thread":False})
    Base.metadata.create_all(engine)
    token="ipb_test_"+"a"*40
    with Session(engine) as db:
        master=Merchant(name="Master",slug="cap-master")
        tenant=Merchant(name="Tenant",slug="cap-tenant")
        db.add_all([master,tenant]);db.flush()
        app=Application(merchant_id=tenant.id,name="Test",environment="test")
        other=Application(merchant_id=tenant.id,name="Other",environment="test")
        db.add_all([app,other]);db.flush()
        key=ApiKey(application_id=app.id,prefix=token[:16],secret_hash=sha256_text(token),last4=token[-4:],scopes=[SCOPE])
        contract=TenantMerchantContract(master_merchant_id=master.id,tenant_merchant_id=tenant.id,
            status="approved",kyc_status="verified",custody_mode="own_shortcode")
        creds=DigestCredentials(IVeriTestConfig("11111111-1111-4111-8111-111111111111",
            "22222222-2222-4222-8222-222222222222"),"synthetic-secret")
        config=ProviderConfiguration(merchant_id=tenant.id,application_id=other.id,provider="iveri",
            environment="sandbox",mode="disabled",enabled=False,
            api_key_ciphertext=seal_credentials(creds,merchant_id=tenant.id,application_id=other.id))
        db.add_all([key,contract,config]);db.commit()
        mid,aid,kid,cid,pid=tenant.id,app.id,key.id,contract.id,config.id
    api=FastAPI()
    api.include_router(router,prefix="/api/v1")
    from routers.developer import router as developer_router
    api.include_router(developer_router,prefix="/api/v1")
    @api.post("/api/v1/payment-intents")
    def forbidden(ctx=Depends(merchant_context)):
        return {"unexpected":True}
    def session():
        with Session(engine) as db:
            yield db
    api.dependency_overrides[get_db]=session
    url="/api/v1/payments/capabilities"
    headers={"Authorization":"Bearer "+token}
    with TestClient(api) as client:
        assert client.get(url).status_code==401
        r=client.get(url,headers=headers)
        assert r.status_code==200,r.text
        assert r.headers["cache-control"]=="no-store"
        body=r.json()
        assert body["merchant_id"]==mid and body["application_id"]==aid
        assert body["lending_integration"]["tenant_live_enabled"] is False
        assert body["lending_integration"]["operations"]
        assert client.post("/api/v1/developer/payment-recovery",headers=headers,json={
            "resource_type":"payout","idempotency_key":"fixture"}).status_code==403
        card=next(p for p in body["providers"] if p["provider"]=="iveri")
        assert card["local_test_credentials_configured"] is False
        assert all(op["execution_authorized"] is False for p in body["providers"] for op in p["operations"])
        assert client.post("/api/v1/payment-intents",headers=headers).status_code==403
        with Session(engine) as db:
            cfg=db.get(ProviderConfiguration,pid)
            cfg.application_id=aid
            cfg.api_key_ciphertext=seal_credentials(creds,merchant_id=mid,application_id=aid)
            db.commit()
        r=client.get(url,headers=headers)
        assert r.status_code==200
        assert r.json()["providers"][1]["local_test_credentials_configured"] is True
        assert "synthetic-secret" not in r.text
        with Session(engine) as db:
            db.get(TenantMerchantContract,cid).expires_at=datetime.now(timezone.utc)-timedelta(days=1)
            db.commit()
        assert client.get(url,headers=headers).status_code==403
        with Session(engine) as db:
            db.get(TenantMerchantContract,cid).expires_at=None
            db.get(ApiKey,kid).scopes=[SCOPE,"*"]
            db.commit()
        assert client.get(url,headers=headers).status_code==403
        with Session(engine) as db:
            db.get(ApiKey,kid).scopes=[SCOPE]
            db.get(Application,aid).status="inactive"
            db.commit()
        assert client.get(url,headers=headers).status_code==401
        with Session(engine) as db:
            db.get(Application,aid).status="active"
            db.get(ApiKey,kid).revoked_at=datetime.now(timezone.utc)
            db.commit()
        assert client.get(url,headers=headers).status_code==401
    engine.dispose()
