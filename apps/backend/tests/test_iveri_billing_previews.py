from datetime import date, datetime, timezone
from decimal import Decimal
import pytest
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from database.base import Base
from database.models import Merchant, Application, IVeriBillingPreview, JournalEntry, PaymentIntent
from providers.iveri.draft_service import create_draft
from providers.iveri.pricing_store import freeze_fixture
from providers.iveri.billing_previews import prepare_billing_preview,retrieve_billing_preview

MONTH=date(2020,2,1)
STAMP=datetime(2020,2,10,tzinfo=timezone.utc)


def test_closed_month_preview_history():
    engine=create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        m=Merchant(name="Billing fixture",slug="billing-fixture")
        db.add(m);db.flush()
        app=Application(merchant_id=m.id,name="Test",environment="test")
        other=Application(merchant_id=m.id,name="Other",environment="test")
        db.add_all([app,other]);db.flush()
        scope=dict(merchant_id=m.id,application_id=app.id)
        draft=create_draft(db,**scope,key="one",reference="one",amount=Decimal("2000"))
        fee=freeze_fixture(db,**scope,draft_id=draft.id,provider_cost=Decimal("10"),as_of=STAMP)
        fee.created_at=STAMP
        db.flush()
        args=dict(**scope,month=MONTH)
        first=prepare_billing_preview(db,**args)
        ident=first.id
        assert first.ends_on==date(2020,2,29)
        assert first.quoted_commission_minor==2000
        assert prepare_billing_preview(db,**args).id==ident
        read=dict(**scope,preview_id=ident)
        frozen=retrieve_billing_preview(db,**read)
        assert frozen["billable_minor"]==frozen["recognized_revenue_minor"]==0
        assert not frozen["invoice_issued"] and not frozen["posting_enabled"]
        with pytest.raises(ValueError):
            retrieve_billing_preview(db,**{**read,"application_id":other.id})
        for invalid in (date(2020,2,2),date(9999,12,1)):
            with pytest.raises(ValueError):
                prepare_billing_preview(db,**{**args,"month":invalid})
        draft.state="cancelled";db.flush()
        with pytest.raises(ValueError,match="history changed"):
            prepare_billing_preview(db,**args)
        assert retrieve_billing_preview(db,**read)==frozen
        assert db.scalar(select(func.count()).select_from(IVeriBillingPreview))==1
        first.evidence_sha256="0"*64;db.flush()
        with pytest.raises(ValueError):
            retrieve_billing_preview(db,**read)
        first.evidence_sha256=frozen["evidence_sha256"];db.flush()
        assert db.scalar(select(func.count()).select_from(JournalEntry))==0
        assert db.scalar(select(func.count()).select_from(PaymentIntent))==0
        db.commit()
        assert retrieve_billing_preview(db,**read)==frozen
    engine.dispose()
