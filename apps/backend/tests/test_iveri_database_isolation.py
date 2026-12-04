"""Defense in depth: direct database writes cannot enable iVeri routing."""
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from database.base import Base
from database.models import Merchant, Application, ProviderConfiguration, GatewayProviderConfiguration


def test_provider_isolation_constraints():
    engine=create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        merchant=Merchant(name="Isolation",slug="isolation-fixture")
        db.add(merchant);db.flush()
        app=Application(merchant_id=merchant.id,name="Test",environment="test")
        db.add(app);db.flush()
        scope=dict(merchant_id=merchant.id,application_id=app.id)
        defaults=dict(**scope,provider="iveri",environment="sandbox",mode="disabled",enabled=False)
        row=ProviderConfiguration(**defaults)
        mpesa=ProviderConfiguration(**{**defaults,"provider":"mpesa","environment":"live","mode":"live","enabled":True})
        gateway=GatewayProviderConfiguration(provider="mpesa",environment="live",mode="live",enabled=True,active=True)
        db.add_all([row,mpesa,gateway]);db.commit()
        for change in ({"enabled":True},{"environment":"live"},{"mode":"simulator"},{"application_id":None},{"provider":" iVeri "}):
            with pytest.raises(IntegrityError):
                with db.begin_nested():
                    for key,value in change.items():
                        setattr(row,key,value)
                    db.flush()
            assert row.provider=="iveri" and row.enabled is False
        for change in ({"enabled":True},{"active":True},{"mode":"live"},{"environment":"live"},{"provider":"IVERI"}):
            with pytest.raises(IntegrityError):
                with db.begin_nested():
                    db.add(GatewayProviderConfiguration(**{**dict(provider="iveri",environment="sandbox",
                        mode="disabled",enabled=False,active=False),**change}))
                    db.flush()
        db.add(GatewayProviderConfiguration(provider="iveri",environment="sandbox",
            mode="disabled",enabled=False,active=False))
        db.commit()
        assert mpesa.enabled is True and gateway.enabled is True and gateway.active is True
        assert len(db.scalars(select(ProviderConfiguration)).all())==2
    engine.dispose()
