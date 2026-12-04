"""Concurrent offline batch rehearsals on disposable PostgreSQL only."""
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier

import pytest
from sqlalchemy import select, func, text
from database.config.config import settings
from database.models import (Merchant, Application, ProviderConfiguration, CardInstallment,
    CardBatch, CardBatchItem, CollectionDraft, PaymentIntent, JournalEntry)
from database.session import SessionLocal, engine
from providers.iveri.authentication import DigestCredentials
from providers.iveri.config import IVeriTestConfig
from providers.iveri.cards import CardToken
from providers.iveri.credential_binding import seal_credentials
from services.payment_customers import register_customer
from services.payment_tokens import register_fixture
from services.card_consents import register_consent_fixture
from services.card_installments import plan_installment
from services.card_batches import prepare_batch_run

pytestmark=pytest.mark.skipif(
    os.environ.get("PG_FINANCIAL_CONCURRENCY_TEST")!="true" or engine.dialect.name!="postgresql",
    reason="Requires disposable PostgreSQL test mode")
DAY=date(2026,12,4)


@pytest.fixture
def schedule(monkeypatch):
    monkeypatch.setattr(settings,"DATA_ENCRYPTION_KEY","synthetic-test-encryption-key-only-12345")
    with SessionLocal() as db:
        merchant=Merchant(name="Batch race",slug="batch-race")
        db.add(merchant);db.flush()
        app=Application(merchant_id=merchant.id,name="Test",environment="test")
        db.add(app);db.flush()
        scope=dict(merchant_id=merchant.id,application_id=app.id)
        creds=DigestCredentials(IVeriTestConfig("11111111-1111-4111-8111-111111111111",
            "22222222-2222-4222-8222-222222222222"),"synthetic-secret")
        db.add(ProviderConfiguration(**scope,provider="iveri",environment="sandbox",
            mode="disabled",enabled=False,api_key_ciphertext=seal_credentials(creds,**scope)))
        db.flush()
        customer=register_customer(db,**scope,key="customer",external_reference="customer")
        args=dict(**scope,customer_id=customer.id)
        token=register_fixture(db,**args,token=CardToken(
            "33333333-3333-4333-8333-333333333333","1234........5678","1229"))
        consent=register_consent_fixture(db,**args,public_token=token.public_token,
            reference="consent",evidence_sha256="a"*64,maximum_minor=1000,
            starts_on=DAY,ends_on=date(2027,12,4),frequency="monthly")
        installment=plan_installment(db,**args,consent_id=consent.id,due_on=DAY,amount_minor=1000)
        iid=installment.id
        db.commit()
        return scope,iid


def run_pair(scope,keys):
    barrier=Barrier(2)
    def run(key):
        with SessionLocal() as db:
            db.execute(text("SET LOCAL lock_timeout = '5s'"))
            db.execute(text("SET LOCAL statement_timeout = '10s'"))
            barrier.wait(timeout=10)
            result=prepare_batch_run(db,**scope,key=key,today=DAY)
            db.commit()
            return result
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs=[pool.submit(run,key) for key in keys]
        return [j.result(timeout=20) for j in jobs]


def assert_reserved(iid,batches):
    with SessionLocal() as db:
        row=db.get(CardInstallment,iid)
        assert row.state=="reserved" and row.version==1 and row.draft_id
        assert db.scalar(select(func.count()).select_from(CardBatch))==batches
        assert db.scalar(select(func.count()).select_from(CardBatchItem))==1
        assert db.scalar(select(func.count()).select_from(CollectionDraft))==1
        item=db.scalar(select(CardBatchItem))
        assert item.draft_id==row.draft_id and item.installment_id==iid and item.outcome=="reserved"
        assert db.scalar(select(func.count()).select_from(PaymentIntent))==0
        assert db.scalar(select(func.count()).select_from(JournalEntry))==0


def test_competing_batches_reserve_installment_once(schedule):
    scope,iid=schedule
    results=run_pair(scope,["first","second"])
    assert sorted(r["reserved_count"] for r in results)==[0,1]
    assert all(r["execution_authorized"] is False for r in results)
    assert_reserved(iid,2)


def test_identical_batch_keys_return_same_history(schedule):
    scope,iid=schedule
    results=run_pair(scope,["same","same"])
    assert results[0]==results[1]
    assert results[0]["reserved_count"]==1
    assert_reserved(iid,1)


def test_batch_rollback_releases_installment_and_draft(schedule):
    scope,iid=schedule
    with SessionLocal() as db:
        assert prepare_batch_run(db,**scope,key="rollback",today=DAY)["reserved_count"]==1
        db.rollback()
    with SessionLocal() as db:
        assert db.get(CardInstallment,iid).state=="planned"
        assert db.scalar(select(func.count()).select_from(CollectionDraft))==0
        assert db.scalar(select(func.count()).select_from(CardBatch))==0
        assert prepare_batch_run(db,**scope,key="replacement",today=DAY)["reserved_count"]==1
        db.commit()
    assert_reserved(iid,1)
