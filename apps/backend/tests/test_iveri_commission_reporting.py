from datetime import date, datetime, timezone
from decimal import Decimal
import pytest
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from database.base import Base
from database.models import Merchant, Application, CardPOSTerminal, CardPOSSale, JournalEntry, PaymentIntent
from database.models.card_pos import CardPOSFeeSnapshot
from providers.iveri.draft_service import create_draft
from providers.iveri.pricing_store import freeze_fixture
from providers.iveri.commission_reporting import commission_statement
from services.card_refunds import register_original_fixture, reserve_refund, cancel_refund
from services.card_refund_fees import freeze_refund_fee

DAY=date(2026,12,4)
STAMP=datetime(2026,12,3,22,0,tzinfo=timezone.utc)


def test_statement_history_is_not_billing():
    engine=create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        merchant=Merchant(name="Statement",slug="statement-fixture")
        db.add(merchant);db.flush()
        app=Application(merchant_id=merchant.id,name="Test",environment="test")
        other=Application(merchant_id=merchant.id,name="Other",environment="test")
        db.add_all([app,other]);db.flush()
        scope=dict(merchant_id=merchant.id,application_id=app.id)
        draft=create_draft(db,**scope,key="card",reference="card",amount=Decimal("2000"))
        card=freeze_fixture(db,**scope,draft_id=draft.id,provider_cost=Decimal("10"),as_of=STAMP)
        card.created_at=STAMP
        original=register_original_fixture(db,**scope,reference="original",amount_minor=100000)
        args=dict(**scope,original_id=original.id)
        refund=reserve_refund(db,**args,key="refund",amount_minor=50000)
        fee=freeze_refund_fee(db,**args,refund_id=refund.id,provider_cost_minor=250)
        fee.created_at=STAMP
        cancel_refund(db,**args,refund_id=refund.id,expected_version=0)
        terminal=CardPOSTerminal(application_id=app.id,device_make="Fixture",device_model="Fixture",
            device_serial="TEST-REPORT",terminal_code="POS01",credential_revision="a"*64,state="revoked",version=1)
        db.add(terminal);db.flush()
        sale=CardPOSSale(terminal_id=terminal.id,idempotency_key="sale",reference="sale",
            amount_minor=100000,terminal_version=0,credential_revision="a"*64)
        db.add(sale);db.flush()
        pos=CardPOSFeeSnapshot(sale_id=sale.id,principal_minor=100000,provider_cost_minor=1500,
            commission_minor=750,created_at=STAMP)
        db.add(pos);db.flush()
        report=commission_statement(db,**scope,starts_on=DAY,ends_on=DAY)
        assert report["quoted_count"]==3
        by_op={r["operation"]:r for r in report["lines"]}
        assert by_op["card_collection"]["commission_minor"]==2000
        assert by_op["refund"]["commission_minor"]==500 and by_op["refund"]["state"]=="cancelled"
        assert by_op["pos"]["commission_minor"]==750 and by_op["pos"]["state"]=="terminal_revoked"
        assert all(r["quoted_on"]==DAY.isoformat() and r["billable"] is False for r in report["lines"])
        assert report["billable_minor"]==report["recognized_revenue_minor"]==0
        assert not report["invoice_issued"] and not report["posting_enabled"]
        assert commission_statement(db,**scope,starts_on=date(2026,12,3),ends_on=date(2026,12,3))["quoted_count"]==0
        assert commission_statement(db,merchant_id=merchant.id,application_id=other.id,starts_on=DAY,ends_on=DAY)["quoted_count"]==0
        with pytest.raises(ValueError):
            commission_statement(db,**{**scope,"merchant_id":"foreign"},starts_on=DAY,ends_on=DAY)
        with pytest.raises(ValueError):
            commission_statement(db,**scope,starts_on=date(2026,1,1),ends_on=DAY)
        assert db.scalar(select(func.count()).select_from(JournalEntry))==0
        assert db.scalar(select(func.count()).select_from(PaymentIntent))==0
        db.commit()
    engine.dispose()
