from datetime import datetime, timezone
from decimal import Decimal
import json
import httpx
import pytest
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from database.base import Base
from database.config.config import settings
from database.models import Merchant, Application, ProviderConfiguration, JournalEntry, PaymentIntent
from database.models.iveri import IVeriRehearsalRecord
from providers.iveri.authentication import DigestCredentials
from providers.iveri.config import IVeriTestConfig
from providers.iveri.credential_binding import seal_credentials
from providers.iveri.draft_service import create_draft
from providers.iveri.preparation import prepare_test_attempt
from providers.iveri.rehearsal_store import run_prepared_fixture

NOW=datetime(2026,12,4,tzinfo=timezone.utc)
APP="22222222-2222-4222-8222-222222222222"
PROVISIONED_CERT="66666666-6666-4666-8666-666666666666"
PROVISIONED_APP="77777777-7777-4777-8777-777777777777"
REQ="44444444-4444-4444-8444-444444444444"
TOKEN="33333333-3333-4333-8333-333333333333"


def test_prepared_fixture_persistence(monkeypatch):
    monkeypatch.setattr(settings,"DATA_ENCRYPTION_KEY","synthetic-test-encryption-key-only-12345")
    engine=create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    calls=[]
    wire={}
    def assert_redacted_request(request):
        for forbidden in (PROVISIONED_CERT,PROVISIONED_APP,"provisioned-private-secret","private-merchant-reference"):
            assert forbidden.lower() not in request.content.decode().lower()
    def debit(request):
        assert_redacted_request(request)
        tx=json.loads(request.content)["Transaction"]
        wire.update(tx)
        assert tx["MerchantReference"].startswith("fixture-") and tx["MerchantTrace"].startswith("trace-")
        calls.append(tx["Command"])
        assert tx["Mode"]=="Test" and tx["Amount"]=="2000"
        return httpx.Response(200,json={"Version":"2.0","Direction":"Response","Transaction":{
            **tx,"RequestID":REQ,"TransactionIndex":TOKEN,"Result":{"Status":"0","Code":"0"}}})
    def status(request):
        assert_redacted_request(request)
        sent=json.loads(request.content)["Enquiry"]
        calls.append(sent["Command"])
        return httpx.Response(200,json={"Version":"2.0","Direction":"Response","Enquiry":{
            **sent,"TransactionStatus":{"ApplicationID":APP,"Command":"Debit","MerchantReference":wire["MerchantReference"],
            "MerchantTrace":wire["MerchantTrace"],"Currency":"LSL","Amount":"2000","RequestID":REQ,
            "Result":{"Status":"0","Code":"0"}}}})
    with Session(engine) as db:
        m=Merchant(name="Rehearsal",slug="rehearsal-store")
        db.add(m);db.flush()
        a=Application(merchant_id=m.id,name="Test",environment="test")
        db.add(a);db.flush()
        scope=dict(merchant_id=m.id,application_id=a.id)
        credentials=DigestCredentials(IVeriTestConfig(PROVISIONED_CERT,PROVISIONED_APP),"provisioned-private-secret")
        cfg=ProviderConfiguration(**scope,provider="iveri",environment="sandbox",mode="disabled",
            enabled=False,api_key_ciphertext=seal_credentials(credentials,**scope))
        db.add(cfg);db.flush()
        draft=create_draft(db,**scope,key="fixture",reference="private-merchant-reference",amount=Decimal("20"))
        args=dict(**scope,draft_id=draft.id)
        def run(**extra):
            return run_prepared_fixture(db,**{**args,"now":NOW,
                "debit_transport":httpx.MockTransport(debit),"status_transport":httpx.MockTransport(status),**extra})
        with pytest.raises(ValueError):
            run()
        assert not calls
        prep=prepare_test_attempt(db,**args,estimated_provider_cost=Decimal("1"))
        result=run()
        assert result["outcome"]=="consistent_fixture_approval"
        assert result["source"]=="offline_fixture"
        assert all(result[k] is False for k in ("retry_authorized","provider_certified","execution_authorized","posting_enabled"))
        assert calls==["Debit","TransactionStatus"]
        assert run()==result
        assert calls==["Debit","TransactionStatus"]
        db.commit()
        assert run()==result
        assert calls==["Debit","TransactionStatus"]
        with pytest.raises(ValueError):
            run(merchant_id="other")
        cfg.api_key_ciphertext=seal_credentials(credentials,**scope)
        db.flush()
        with pytest.raises(ValueError):
            run()
        assert calls==["Debit","TransactionStatus"]
        assert db.scalar(select(func.count()).select_from(IVeriRehearsalRecord))==1
        assert db.scalar(select(func.count()).select_from(JournalEntry))==0
        assert db.scalar(select(func.count()).select_from(PaymentIntent))==0
    engine.dispose()
