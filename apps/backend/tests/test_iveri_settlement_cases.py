from decimal import Decimal
import pytest
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from database.base import Base
from database.models import Merchant, Application, IVeriSettlementCase, JournalEntry, PaymentIntent
from providers.iveri.reconciliation import CollectionRow
from providers.iveri.settlement_reconciliation import BankSettlementFixture
from providers.iveri.settlement_cases import record_case, review_case, list_cases

SUBMITTER="11111111-1111-4111-8111-111111111111"
REVIEWER="22222222-2222-4222-8222-222222222222"


def test_case_lifecycle():
    engine=create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        merchant=Merchant(name="Case fixture",slug="case-fixture")
        db.add(merchant);db.flush()
        app=Application(merchant_id=merchant.id,name="Test",environment="test")
        other=Application(merchant_id=merchant.id,name="Other",environment="test")
        db.add_all([app,other]);db.flush()
        scope=dict(merchant_id=merchant.id,application_id=app.id)
        terms=dict(merchant_id=merchant.id,acquirer="Nedbank-fixture",merchant_usn="000001",cycle="00001")
        row=CollectionRow(**terms,recon_reference="00000001",gross=Decimal("2000"),provider_cost=Decimal("30"))
        bank=BankSettlementFixture(**terms,deposit_reference="deposit-1",amount=Decimal("1969"))
        args=dict(**terms,application_id=app.id,expected=(row,),reported=(row,),deposits=(bank,),submitted_by=SUBMITTER)
        case=record_case(db,**args)
        cid=case.id
        assert record_case(db,**args).id==cid
        assert db.scalar(select(func.count()).select_from(IVeriSettlementCase))==1
        payload=list_cases(db,**scope)[0]
        assert payload["bank_difference_minor"]==-100
        assert payload["state"]=="open" and not payload["settlement_verified"]
        assert list_cases(db,merchant_id=merchant.id,application_id=other.id)==[]
        review=dict(**scope,case_id=cid,expected_version=0,accept=True)
        with pytest.raises(ValueError):
            review_case(db,**review,reviewed_by=SUBMITTER)
        with pytest.raises(ValueError):
            review_case(db,**{**review,"application_id":other.id},reviewed_by=REVIEWER)
        assert review_case(db,**review,reviewed_by=REVIEWER).state=="reviewed"
        with pytest.raises(ValueError):
            review_case(db,**review,reviewed_by=REVIEWER)
        assert record_case(db,**args).state=="reviewed"
        assert list_cases(db,**scope)[0]["posting_enabled"] is False
        assert db.scalar(select(func.count()).select_from(JournalEntry))==0
        assert db.scalar(select(func.count()).select_from(PaymentIntent))==0
        db.commit()
        assert db.get(IVeriSettlementCase,cid).version==1
    engine.dispose()
