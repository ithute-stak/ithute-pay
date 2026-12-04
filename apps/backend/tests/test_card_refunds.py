from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
import pytest
from database.base import Base
from database.models import Merchant, Application, PaymentIntent, JournalEntry
from services.card_refunds import register_original_fixture, reserve_refund, cancel_refund
from services.card_refund_fees import freeze_refund_fee, fee_payload


def test_refund_fixture_lifecycle():
    engine=create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        merchant=Merchant(name="Refund fixture",slug="refund-fixture")
        db.add(merchant);db.flush()
        app=Application(merchant_id=merchant.id,name="Refund test",environment="test")
        db.add(app);db.flush()
        scope=dict(merchant_id=merchant.id,application_id=app.id)
        original=register_original_fixture(db,**scope,reference="fixture-one",amount_minor=200000)
        args=dict(**scope,original_id=original.id)
        first=reserve_refund(db,**args,key="first",amount_minor=50000)
        assert reserve_refund(db,**args,key="first",amount_minor=50000).id==first.id
        with pytest.raises(ValueError):
            reserve_refund(db,**args,key="first",amount_minor=1)
        fees=dict(**args,refund_id=first.id,provider_cost_minor=250)
        snapshot=freeze_refund_fee(db,**fees)
        assert fee_payload(snapshot)["total_merchant_cost_minor"]==50750
        assert fee_payload(snapshot)["execution_authorized"] is False
        assert freeze_refund_fee(db,**fees).refund_id==first.id
        with pytest.raises(ValueError):
            freeze_refund_fee(db,**{**fees,"provider_cost_minor":251})
        second=reserve_refund(db,**args,key="second",amount_minor=150000)
        assert original.reserved_minor==200000
        with pytest.raises(ValueError):
            reserve_refund(db,**args,key="excess",amount_minor=1)
        with pytest.raises(ValueError):
            reserve_refund(db,**{**args,"merchant_id":"wrong"},key="wrong",amount_minor=1)
        cancel_refund(db,**args,refund_id=first.id,expected_version=0)
        assert original.reserved_minor==150000
        with pytest.raises(ValueError):
            cancel_refund(db,**args,refund_id=first.id,expected_version=0)
        assert reserve_refund(db,**args,key="first",amount_minor=50000).state=="cancelled"
        assert freeze_refund_fee(db,**fees).commission_minor==500
        reserve_refund(db,**args,key="third",amount_minor=50000)
        assert original.reserved_minor==200000
        assert db.scalar(select(func.count()).select_from(PaymentIntent))==0
        assert db.scalar(select(func.count()).select_from(JournalEntry))==0
        db.commit()
    engine.dispose()
