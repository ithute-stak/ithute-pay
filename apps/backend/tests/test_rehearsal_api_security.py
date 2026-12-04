"""Real bearer credentials against registered rehearsal routers; no provider transport."""
from datetime import datetime, timezone, date, timedelta
from fastapi import FastAPI, Depends
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from database.base import Base
from database.config.config import settings
from database.models import Merchant, Application, ApiKey, ProviderConfiguration, PaymentIntent, JournalEntry
from database.models.tenancy import TenantMerchantContract
from database.session import get_db
from core.access_control import merchant_context
from services.security_service import sha256_text
from routers import collections, customers, card_batches, card_refunds, card_payment_requests, card_pos
from services.payment_customers import register_customer
from services.card_pos import register_terminal_fixture
from services.card_refunds import register_original_fixture
from providers.iveri.config import IVeriTestConfig
from providers.iveri.authentication import DigestCredentials
from providers.iveri.credential_binding import seal_credentials

ROUTES={"collections":"/payments/collections","customers":"/customers","batches":"/payments/batches",
        "refunds":"/payments/refund-fixtures","requests":"/payments/card-requests","pos":"/payments/pos-terminals"}


def test_rehearsal_api_scope_matrix_and_lifecycle(monkeypatch):
    monkeypatch.setattr(settings,"API_SIGNATURE_REQUIRED_BY_DEFAULT",False)
    monkeypatch.setattr(settings,"DATA_ENCRYPTION_KEY","synthetic-test-encryption-key-only-12345")
    monkeypatch.setattr(card_payment_requests,"today",lambda:date(2026,12,4))
    engine=create_engine("sqlite://",poolclass=StaticPool,connect_args={"check_same_thread":False})
    Base.metadata.create_all(engine)
    headers={}
    with Session(engine) as db:
        master=Merchant(name="Master",slug="security-master")
        merchants=[Merchant(name=f"Merchant {i}",slug=f"security-merchant-{i}") for i in range(2)]
        db.add_all([master,*merchants]);db.flush()
        contracts=[TenantMerchantContract(master_merchant_id=master.id,tenant_merchant_id=m.id,
            status="approved",kyc_status="verified",custody_mode="own_shortcode") for m in merchants]
        apps=[Application(merchant_id=m.id,name=f"Test {i}",environment="test")
              for i,m in enumerate([merchants[0],merchants[0],merchants[1]])]
        db.add_all([*contracts,*apps]);db.flush()
        for i,a in enumerate(apps):
            for j,name in enumerate(ROUTES):
                token=f"ipb_test_{i}{j}"+"x"*38
                key=ApiKey(application_id=a.id,prefix=token[:16],secret_hash=sha256_text(token),
                    last4=token[-4:],scopes=[f"payments:{name}:test"])
                db.add(key)
                headers[i,name]={"Authorization":"Bearer "+token,"Idempotency-Key":f"key-{name}"}
        scope=dict(merchant_id=merchants[0].id,application_id=apps[0].id)
        creds=DigestCredentials(IVeriTestConfig("11111111-1111-4111-8111-111111111111",
            "22222222-2222-4222-8222-222222222222"),"synthetic-secret")
        db.add(ProviderConfiguration(**scope,provider="iveri",environment="sandbox",mode="disabled",
            enabled=False,api_key_ciphertext=seal_credentials(creds,**scope)))
        db.flush()
        customer=register_customer(db,**scope,key="fixture",external_reference="fixture")
        terminal=register_terminal_fixture(db,**scope,device_make="Synthetic",device_model="Fixture",
            device_serial="TEST-SCOPE-001",terminal_code="POS01")
        original=register_original_fixture(db,**scope,reference="fixture",amount_minor=100000)
        cid,tid,oid=customer.id,terminal.id,original.id
        contract_id=contracts[0].id
        db.commit()
    api=FastAPI()
    for module in (collections,customers,card_batches,card_refunds,card_payment_requests,card_pos):
        api.include_router(module.router,prefix="/api/v1")
    @api.post("/api/v1/payment-intents")
    def execution(ctx=Depends(merchant_context)):
        raise AssertionError("Rehearsal key reached execution boundary")
    def session():
        with Session(engine) as db:
            yield db
    api.dependency_overrides[get_db]=session
    urls={name:"/api/v1"+path for name,path in ROUTES.items()}
    with TestClient(api) as client:
        for name,url in urls.items():
            assert client.get(url).status_code==401
            response=client.get(url,headers=headers[0,name])
            assert response.status_code==200,(name,response.text)
            for other in ROUTES:
                if other!=name:
                    assert client.get(url,headers=headers[0,other]).status_code==403
            assert client.post("/api/v1/payment-intents",headers=headers[0,name]).status_code==403
            for i in (1,2):
                assert client.get(url,headers=headers[i,name]).json()==[]
        path=urls["requests"]
        data={"customer_id":cid,"reference":"request","amount_minor":10000,"expires_on":"2026-12-31"}
        response=client.post(path,json=data,headers=headers[0,"requests"])
        assert response.status_code==200,response.text
        request=response.json()
        assert request["checkout_url"] is None and request["execution_authorized"] is False
        assert client.post(path,json=data,headers=headers[0,"requests"]).json()==request
        request_path=path+"/"+request["id"]
        sale_path=urls["pos"]+"/"+tid+"/sales"
        refund_path=urls["refunds"]+"/"+oid+"/refunds"
        for i in (1,2):
            assert client.get(request_path,headers=headers[i,"requests"]).status_code==404
            assert client.post(request_path+"/cancel",json={"version":0},headers=headers[i,"requests"]).status_code==404
            assert client.get(sale_path,headers=headers[i,"pos"]).status_code==404
            assert client.post(sale_path,json={"reference":"sale","amount_minor":1000},headers=headers[i,"pos"]).status_code==404
            assert client.post(urls["pos"]+"/"+tid+"/revoke",json={"version":0},headers=headers[i,"pos"]).status_code==404
            assert client.get(refund_path,headers=headers[i,"refunds"]).status_code==404
            assert client.post(refund_path,json={"amount_minor":1000},headers=headers[i,"refunds"]).status_code==404
        sale_data={"reference":"sale","amount_minor":1000}
        sale=client.post(sale_path,json=sale_data,headers=headers[0,"pos"])
        assert sale.status_code==200,sale.text
        assert sale.json()["execution_authorized"] is False
        assert client.post(sale_path,json=sale_data,headers=headers[0,"pos"]).json()==sale.json()
        invalid=client.post(sale_path,json={**sale_data,"pin":"sensitive-fixture"},headers=headers[0,"pos"])
        assert invalid.status_code==422 and "sensitive-fixture" not in invalid.text
        refund=client.post(refund_path,json={"amount_minor":70000},headers=headers[0,"refunds"])
        assert refund.status_code==200,refund.text
        assert refund.json()["execution_authorized"] is False
        assert client.post(refund_path,json={"amount_minor":70001},headers=headers[0,"refunds"]).status_code==409
        batch=client.post(urls["batches"],json={"due_on":"2026-12-04"},headers=headers[0,"batches"])
        assert batch.status_code==200,batch.text
        assert batch.json()["reserved_count"]==0
        for i in (1,2):
            assert client.get(urls["batches"]+"/"+batch.json()["id"],headers=headers[i,"batches"]).status_code==404
        assert client.post(request_path+"/cancel",json={"version":0},headers=headers[0,"requests"]).json()["state"]=="cancelled"
        assert client.post(urls["pos"]+"/"+tid+"/revoke",json={"version":0},headers=headers[0,"pos"]).json()["state"]=="revoked"
        assert client.post(sale_path,json=sale_data,headers=headers[0,"pos"]).status_code==409
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(PaymentIntent))==0
            assert db.scalar(select(func.count()).select_from(JournalEntry))==0
            db.get(TenantMerchantContract,contract_id).expires_at=datetime.now(timezone.utc)-timedelta(days=1)
            db.commit()
        for name,url in urls.items():
            assert client.get(url,headers=headers[0,name]).status_code==403
    engine.dispose()
