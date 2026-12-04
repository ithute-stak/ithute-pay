import pytest
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from database.base import Base
from database.models import CollectionDraft, Merchant, Application, PaymentIntent, JournalEntry
from database.schemas.collections import CollectionRequest
from services.collection_drafts import create_collection_draft, cancel_collection_draft, collection_payload


def test_collection_draft_lifecycle():
    engine=create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        m=Merchant(name="Synthetic",slug="unified-fixture")
        db.add(m);db.flush()
        a=Application(merchant_id=m.id,name="Test",environment="test")
        b=Application(merchant_id=m.id,name="Other",environment="test")
        live=Application(merchant_id=m.id,name="Live",environment="live")
        db.add_all([a,b,live]);db.flush()
        scope=dict(merchant_id=m.id,application_id=a.id)
        data=dict(amount="2000",reference="repayment-001",instrument={"type":"mobile_money","phone":"+26659000000"})
        args=dict(**scope,key="key-1",request=CollectionRequest(**data))
        row=create_collection_draft(db,**args)
        assert create_collection_draft(db,**args).id==row.id
        assert collection_payload(row)["dispatch_enabled"] is False
        assert "+26659000000" not in str(collection_payload(row))
        with pytest.raises(ValueError):
            create_collection_draft(db,**{**args,"request":CollectionRequest(**{**data,"amount":"2001"})})
        with pytest.raises(ValueError):
            create_collection_draft(db,**{**args,"key":"different"})
        with pytest.raises(ValueError):
            create_collection_draft(db,**{**args,"application_id":live.id})
        other=create_collection_draft(db,**{**args,"application_id":b.id})
        assert other.id!=row.id
        cancel=dict(**scope,draft_id=row.id,expected_version=0)
        assert not cancel_collection_draft(db,**{**cancel,"application_id":b.id})
        assert cancel_collection_draft(db,**cancel)
        assert not cancel_collection_draft(db,**cancel)
        assert create_collection_draft(db,**args).state=="cancelled"
        assert db.scalar(select(func.count()).select_from(CollectionDraft))==2
        assert db.scalar(select(func.count()).select_from(PaymentIntent))==0
        assert db.scalar(select(func.count()).select_from(JournalEntry))==0
    engine.dispose()
