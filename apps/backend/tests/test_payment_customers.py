import pytest
from sqlalchemy import create_engine,select,func
from sqlalchemy.orm import Session
from database.base import Base
from database.models import Merchant,Application,PaymentCustomer,PaymentIntent
from services.payment_customers import register_customer,get_customer,disable_customer,customer_payload


def test_customer_lifecycle():
    engine=create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        m=Merchant(name="Synthetic",slug="customer-fixture")
        n=Merchant(name="Other",slug="other-customer-fixture")
        db.add_all([m,n]);db.flush()
        a=Application(merchant_id=m.id,name="Test",environment="test")
        b=Application(merchant_id=n.id,name="Other",environment="test")
        live=Application(merchant_id=m.id,name="Live",environment="live")
        db.add_all([a,b,live]);db.flush()
        scope=dict(merchant_id=m.id,application_id=a.id)
        args=dict(**scope,key="key-001",external_reference="customer-001")
        row=register_customer(db,**args)
        assert register_customer(db,**args).id==row.id
        assert customer_payload(row)["payment_enabled"] is False
        with pytest.raises(ValueError):
            register_customer(db,**{**args,"external_reference":"different"})
        with pytest.raises(ValueError):
            register_customer(db,**{**args,"key":"different"})
        with pytest.raises(ValueError):
            register_customer(db,**{**args,"application_id":live.id})
        with pytest.raises(ValueError):
            register_customer(db,**{**args,"merchant_id":n.id})
        other=register_customer(db,**{**args,"merchant_id":n.id,"application_id":b.id})
        assert other.id!=row.id
        assert get_customer(db,merchant_id=n.id,application_id=b.id,customer_id=row.id) is None
        disable=dict(**scope,customer_id=row.id,expected_version=0)
        assert disable_customer(db,**disable)
        assert not disable_customer(db,**disable)
        assert register_customer(db,**args).state=="disabled"
        assert db.scalar(select(func.count()).select_from(PaymentCustomer))==2
        assert db.scalar(select(func.count()).select_from(PaymentIntent))==0
    engine.dispose()
