from datetime import datetime, timezone
from decimal import Decimal
import json
import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from database.base import Base
from database.config.config import settings
from database.models import Merchant, Application, ProviderConfiguration
from database.models.iveri import IVeriAttempt, IVeriTransactionDraft, IVeriVerificationObservation
from services.crypto_service import encrypt_local_secret
from providers.iveri.attempts import reserve_attempt
from providers.iveri.draft_service import create_draft
from providers.iveri.verification_store import observe_fixture, posting_eligibility

APP = "22222222-2222-4222-8222-222222222222"
REQ = "44444444-4444-4444-8444-444444444444"


def test_observations_never_authorize_posting(monkeypatch):
    monkeypatch.setattr(settings, "DATA_ENCRYPTION_KEY", "synthetic-test-encryption-key-only-12345")
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[Merchant.__table__, Application.__table__,
        ProviderConfiguration.__table__, IVeriTransactionDraft.__table__,
        IVeriAttempt.__table__, IVeriVerificationObservation.__table__])
    with Session(engine) as db:
        m = Merchant(name="Synthetic", slug="verification-fixture")
        db.add(m); db.flush()
        a = Application(merchant_id=m.id, name="Test", environment="test")
        db.add(a); db.flush()
        scope = dict(merchant_id=m.id, application_id=a.id)
        draft = create_draft(db, **scope, key="key-1", reference="ref-1", amount=Decimal("2000"))
        args = dict(**scope, draft_id=draft.id)
        cfg = ProviderConfiguration(**scope, provider="iveri", environment="sandbox", mode="disabled",
            enabled=False, api_key_ciphertext=encrypt_local_secret(json.dumps({
                "schema":1,"provider":"iveri","environment":"sandbox","merchant_id":m.id,"application_id":a.id,
                "certificate_id":"11111111-1111-4111-8111-111111111111",
                "test_application_id":APP,"digest_secret":"synthetic-secret"})))
        db.add(cfg); db.flush()
        attempt = reserve_attempt(db, **args)
        response = {"Version":"2.0","Direction":"Response","Enquiry":{
            "ApplicationID":APP,"Command":"TransactionStatus","Mode":"Test",
            "OriginalMerchantReference":"ref-1","TransactionStatus":{
                "ApplicationID":APP,"Command":"Debit","MerchantReference":"ref-1",
                "MerchantTrace":attempt.trace,"Amount":"200000","Currency":"LSL",
                "RequestID":REQ,"Result":{"Status":"0","Code":"0"}}}}
        now = datetime(2026,12,3,tzinfo=timezone.utc)
        transport = httpx.MockTransport(lambda r: httpx.Response(200,json=response))
        result = observe_fixture(db, **args, now=now, transport=transport)
        assert result.outcome == "unverified_reported_approval"
        assert result.source == "offline_fixture"
        assert result.request_id == REQ
        response["Enquiry"]["TransactionStatus"]["RequestID"] = "55555555-5555-4555-8555-555555555555"
        mismatch = observe_fixture(db, **args, now=now, transport=transport)
        assert mismatch.outcome == "correlation_mismatch"
        assert mismatch.request_id is None
        response["Enquiry"]["TransactionStatus"]["RequestID"] = REQ
        assert observe_fixture(db, **args, now=now, transport=transport).request_id == REQ
        def timeout(r):
            raise httpx.ReadTimeout("fixture")
        assert observe_fixture(db, **args, now=now, transport=httpx.MockTransport(timeout)).outcome == "unknown"
        assert not posting_eligibility().eligible
        assert draft.state == "draft"
        with pytest.raises(ValueError):
            observe_fixture(db, **{**args,"merchant_id":"other"}, now=now, transport=transport)
        db.commit()
    with Session(engine) as db:
        rows = db.scalars(select(IVeriVerificationObservation)).all()
        assert len(rows) == 4
        assert {r.outcome for r in rows} == {"unknown","unverified_reported_approval","correlation_mismatch"}
        assert not posting_eligibility().eligible
    engine.dispose()
