"""Actual payment routes must not dispatch or price an offline iVeri fixture."""
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
import pytest
from database.base import Base
from database.config.config import settings
from database.models import Merchant, Application, ApiKey, ProviderConfiguration, PaymentIntent, Payout, Transfer, JournalEntry
from database.session import get_db
from integrations.registry import get_provider, PROVIDER_BUILDERS
from routers.payments import router
from services.security_service import sha256_text


def test_iveri_not_executable_even_with_legacy_key(monkeypatch):
    monkeypatch.setattr(settings,"API_SIGNATURE_REQUIRED_BY_DEFAULT",False)
    engine=create_engine("sqlite://",poolclass=StaticPool,connect_args={"check_same_thread":False})
    Base.metadata.create_all(engine)
    token="ipb_test_"+"x"*42
    with Session(engine) as db:
        merchant=Merchant(name="Routing fixture",slug="iveri-routing-fixture")
        db.add(merchant);db.flush()
        app=Application(merchant_id=merchant.id,name="Test",environment="test")
        db.add(app);db.flush()
        db.add(ApiKey(application_id=app.id,prefix=token[:16],secret_hash=sha256_text(token),
            last4=token[-4:],scopes=[]))
        db.add(ProviderConfiguration(merchant_id=merchant.id,application_id=app.id,
            provider="iveri",environment="sandbox",mode="disabled",enabled=False))
        aid=app.id
        db.commit()
        assert set(PROVIDER_BUILDERS)=={"mpesa"}
        with pytest.raises(HTTPException) as exc:
            get_provider("iVeri",db=db,application_id=aid)
        assert exc.value.status_code==400
    api=FastAPI()
    api.include_router(router,prefix="/api/v1")
    def session():
        with Session(engine) as db:
            yield db
    api.dependency_overrides[get_db]=session
    headers={"Authorization":"Bearer "+token,"Idempotency-Key":"fixture-key"}
    with TestClient(api) as client:
        for provider in ("iveri"," iVeri ","golink"):
            base={"amount":"20","currency":"LSL","provider":provider}
            cases=[
                ("/payment-intents",{**base,"customer":{"phone":"26650000000"},"reference":"fixture","confirm":False}),
                ("/payouts",{**base,"destination_phone":"26650000000","reference":"fixture"}),
                ("/transfers",{**base,"receiver_party_code":"12345","reference":"fixture"}),
                ("/payouts/quote",base),
            ]
            for path,payload in cases:
                result=client.post("/api/v1"+path,json=payload,headers=headers)
                assert result.status_code==422,(path,result.text)
        from routers.payments import PayoutQuoteRequest
        assert PayoutQuoteRequest(amount="20",provider=" M-PESA ".replace("-","")).provider=="mpesa"
    with Session(engine) as db:
        for model in (PaymentIntent,Payout,Transfer,JournalEntry):
            assert db.scalar(select(func.count()).select_from(model))==0
    engine.dispose()
