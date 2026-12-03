from datetime import datetime, timezone
from decimal import Decimal
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from database.base import Base
from database.models import Merchant, Application
from database.models.iveri import IVeriTransactionDraft, IVeriPricingSnapshot
from providers.iveri.draft_service import create_draft
from providers.iveri.pricing_store import freeze_fixture, frozen_preview
from providers.iveri.commercial import AgreementFixture
from providers.iveri.pricing import IVeriPricingPolicy


def test_frozen_pricing():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[Merchant.__table__, Application.__table__,
        IVeriTransactionDraft.__table__, IVeriPricingSnapshot.__table__])
    now = datetime(2026,12,3,tzinfo=timezone.utc)
    with Session(engine) as db:
        m = Merchant(name="Synthetic",slug="pricing-fixture")
        db.add(m); db.flush()
        a = Application(merchant_id=m.id,name="Test",environment="test")
        db.add(a); db.flush()
        scope = dict(merchant_id=m.id,application_id=a.id)
        draft = create_draft(db, **scope,key="key-1",reference="ref-1",amount=Decimal("2000"))
        args = dict(**scope,draft_id=draft.id)
        row = freeze_fixture(db, **args,provider_cost=Decimal("10"),as_of=now)
        assert row.commission_minor == 2000
        agreement = AgreementFixture(m.id,"fixture-agreement",1,"approved",now,
            IVeriPricingPolicy(card_collection_percent=Decimal("2")), "fixture-admin",now)
        assert freeze_fixture(db, **args,provider_cost=Decimal("30"),as_of=now,
            agreements=(agreement,)).id == row.id
        assert row.provider_cost_minor == 1000
        db.commit()
    with Session(engine) as db:
        preview = frozen_preview(db, **args)
        assert preview.lines[0].debit == Decimal("20")
        assert preview.lines[1].credit == Decimal("20")
        assert not preview.posting_enabled
        with pytest.raises(ValueError):
            frozen_preview(db, **{**args,"merchant_id":"other"})
    engine.dispose()
