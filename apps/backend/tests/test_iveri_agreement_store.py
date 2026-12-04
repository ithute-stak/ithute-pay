from decimal import Decimal
from types import SimpleNamespace
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from database.base import Base
from database.models import Merchant, Application
from database.models.iveri import IVeriAgreement, IVeriPricingSnapshot, IVeriTransactionDraft
from routers.iveri_agreements import Terms, propose, approve
from providers.iveri.agreement_store import freeze_approved_test_pricing
from providers.iveri.draft_service import create_draft


def test_approved_agreement_replaces_only_future_pricing():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        m = Merchant(name="Synthetic",slug="agreement-fixture")
        db.add(m); db.flush()
        a = Application(merchant_id=m.id,name="Test",environment="test")
        db.add(a); db.commit()
        scope = dict(merchant_id=m.id,application_id=a.id)
        proposer = SimpleNamespace(id="admin-one")
        reviewer = SimpleNamespace(id="admin-two")
        first = propose(m.id,Terms(card_rate=Decimal("2")),db,proposer)
        with pytest.raises(HTTPException) as exc:
            approve(m.id,first["id"],db,proposer)
        assert exc.value.status_code == 409
        approve(m.id,first["id"],db,reviewer)
        d = create_draft(db,**scope,key="key-1",reference="ref-1",amount=Decimal("2000"))
        snap = freeze_approved_test_pricing(db,**scope,draft_id=d.id,provider_cost=Decimal("10"))
        assert snap.commission_minor == 4000
        assert snap.agreement_version == 1
        second = propose(m.id,Terms(card_rate=Decimal("3")),db,proposer)
        approve(m.id,second["id"],db,reviewer)
        assert db.get(IVeriAgreement,first["id"]).status == "retired"
        assert freeze_approved_test_pricing(db,**scope,draft_id=d.id,provider_cost=Decimal("10")).commission_minor == 4000
        new = create_draft(db,**scope,key="key-2",reference="ref-2",amount=Decimal("2000"))
        assert freeze_approved_test_pricing(db,**scope,draft_id=new.id,provider_cost=Decimal("10")).commission_minor == 6000
    engine.dispose()
