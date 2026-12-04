from decimal import Decimal
import json
import pytest
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from database.base import Base
from database.config.config import settings
from database.models import Merchant, Application, ProviderConfiguration
from database.models.iveri import IVeriAttempt, IVeriPricingSnapshot, IVeriJournalPreparation
from providers.iveri.draft_service import create_draft
from providers.iveri.preparation import prepare_test_attempt
from providers.iveri.journal_preparation import prepare_journal
from database.models import JournalEntry, PaymentIntent
from services.crypto_service import encrypt_local_secret


def test_atomic_preparation(monkeypatch):
    monkeypatch.setattr(settings,"DATA_ENCRYPTION_KEY","synthetic-test-encryption-key-only-12345")
    engine=create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        m=Merchant(name="Synthetic",slug="prepare-fixture")
        db.add(m);db.flush()
        a=Application(merchant_id=m.id,name="Test",environment="test")
        db.add(a);db.flush()
        scope=dict(merchant_id=m.id,application_id=a.id)
        d=create_draft(db,**scope,key="key-1",reference="ref-1",amount=Decimal("2000"))
        args=dict(**scope,draft_id=d.id,estimated_provider_cost=Decimal("10"))
        with pytest.raises(ValueError):
            prepare_test_attempt(db,**args)
        assert db.scalar(select(func.count()).select_from(IVeriPricingSnapshot))==0
        cfg=ProviderConfiguration(**scope,provider="iveri",environment="sandbox",
            mode="disabled",enabled=False,api_key_ciphertext=encrypt_local_secret(json.dumps({
                "schema":1,"provider":"iveri","environment":"sandbox","merchant_id":m.id,"application_id":a.id,
            "certificate_id":"11111111-1111-4111-8111-111111111111",
            "test_application_id":"22222222-2222-4222-8222-222222222222",
            "digest_secret":"synthetic-secret"})))
        db.add(cfg);db.flush()
        first=prepare_test_attempt(db,**args)
        assert first["commission"]=="20.00"
        assert first["estimated_provider_cost"]=="10.00"
        assert first["dispatch_enabled"] is False and first["posting_enabled"] is False
        assert first["journal_state"]=="blocked"
        assert prepare_test_attempt(db,**args)==first
        assert db.scalar(select(func.count()).select_from(IVeriJournalPreparation))==1
        with pytest.raises(ValueError):
            prepare_test_attempt(db,**{**args,"estimated_provider_cost":Decimal("11")})
        assert db.scalar(select(func.count()).select_from(IVeriAttempt))==1
        assert db.scalar(select(func.count()).select_from(IVeriPricingSnapshot))==1
        journal_args=dict(**scope,draft_id=d.id)
        attempt=db.scalar(select(IVeriAttempt))
        original_trace=attempt.trace
        attempt.trace="changed-trace"
        db.flush()
        with pytest.raises(ValueError,match="Journal preparation conflict"):
            prepare_test_attempt(db,**args)
        attempt.trace=original_trace
        d.reference="changed-ref"
        db.flush()
        with pytest.raises(ValueError,match="Journal preparation conflict"):
            prepare_test_attempt(db,**args)
        d.reference="ref-1"
        db.flush()
        assert prepare_test_attempt(db,**args)==first
        original_ciphertext=cfg.api_key_ciphertext
        cfg.api_key_ciphertext=encrypt_local_secret(json.dumps({
            "schema":1,"provider":"iveri","environment":"sandbox","merchant_id":m.id,"application_id":a.id,
            "certificate_id":"11111111-1111-4111-8111-111111111111",
            "test_application_id":"22222222-2222-4222-8222-222222222222","digest_secret":"rotated-secret"}))
        db.flush()
        with pytest.raises(ValueError,match="Configuration changed"):
            prepare_journal(db,**journal_args)
        cfg.api_key_ciphertext=original_ciphertext
        db.flush()
        assert prepare_test_attempt(db,**args)==first
        assert db.scalar(select(func.count()).select_from(JournalEntry))==0
        assert db.scalar(select(func.count()).select_from(PaymentIntent))==0
        journal=db.scalar(select(IVeriJournalPreparation))
        journal.fingerprint="0"*64
        db.flush()
        with pytest.raises(ValueError):
            prepare_test_attempt(db,**args)
        db.rollback()
    engine.dispose()
