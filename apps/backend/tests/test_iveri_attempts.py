import base64
import json
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from database.base import Base
from database.config.config import settings
from database.models import Merchant, Application, ProviderConfiguration
from database.models.iveri import IVeriAttempt, IVeriTransactionDraft, IVeriNotificationReceipt
from services.crypto_service import encrypt_local_secret
from providers.iveri.attempts import reserve_attempt
from providers.iveri.draft_service import create_draft
from providers.iveri.receipt_store import record_reserved_fixture

APP = "22222222-2222-4222-8222-222222222222"
REQ = "44444444-4444-4444-8444-444444444444"


def test_reserved_attempt_binding(monkeypatch):
    monkeypatch.setattr(settings, "DATA_ENCRYPTION_KEY", "synthetic-test-encryption-key-only-12345")
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[Merchant.__table__, Application.__table__,
        ProviderConfiguration.__table__, IVeriTransactionDraft.__table__,
        IVeriAttempt.__table__, IVeriNotificationReceipt.__table__])
    with Session(engine) as db:
        m = Merchant(name="Synthetic", slug="attempt-fixture")
        db.add(m); db.flush()
        a = Application(merchant_id=m.id, name="Test", environment="test")
        db.add(a); db.flush()
        scope = dict(merchant_id=m.id, application_id=a.id)
        d = create_draft(db, **scope, key="key-1", reference="ref-1", amount=Decimal("2000"))
        args = dict(**scope, draft_id=d.id)
        with pytest.raises(ValueError):
            reserve_attempt(db, **args)
        configuration = ProviderConfiguration(**scope, provider="iveri", environment="sandbox",
            mode="disabled", enabled=False, api_key_ciphertext=encrypt_local_secret(json.dumps({
                "schema":1,"provider":"iveri","environment":"sandbox","merchant_id":m.id,"application_id":a.id,
                "certificate_id":"11111111-1111-4111-8111-111111111111",
                "test_application_id":APP,"digest_secret":"synthetic-secret"})))
        db.add(configuration); db.flush()
        attempt = reserve_attempt(db, **args)
        assert attempt.provider_application_id == APP
        assert reserve_attempt(db, **args).id == attempt.id
        assert attempt.state == "prepared"
        with pytest.raises(ValueError):
            reserve_attempt(db, **{**args,"merchant_id":"other"})
        def packet(trace):
            xml = (f'<V_XML Version="2.0" Direction="Response"><Transaction ApplicationID="{APP}" '
                f'Command="Debit" Mode="Test" RequestID="{REQ}"><Result Status="0" Code="0"/>'
                f'<MerchantReference>ref-1</MerchantReference><MerchantTrace>{trace}</MerchantTrace>'
                '<Amount>200000</Amount><Currency>LSL</Currency></Transaction></V_XML>')
            return json.dumps({"Response":base64.b64encode(xml.encode()).decode()}).encode()
        assert record_reserved_fixture(db, **args, body=packet("incorrect")) == "correlation_mismatch"
        assert record_reserved_fixture(db, **args, body=packet(attempt.trace)) == "recorded_unverified"
        assert record_reserved_fixture(db, **args, body=packet(attempt.trace)) == "duplicate"
        assert d.state == "draft"
        assert len(db.scalars(select(IVeriAttempt)).all()) == 1
        configuration.api_key_ciphertext = None
        db.flush()
        with pytest.raises(ValueError):
            reserve_attempt(db, **args)
        db.commit()
    engine.dispose()
