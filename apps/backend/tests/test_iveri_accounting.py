from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
import pytest

from providers.iveri.commercial import price_collection
from providers.iveri.accounting import preview_collection
from services.ledger import ACCOUNT_DEFINITIONS


def priced(operation="card_collection"):
    return price_collection(merchant_id="merchant", operation=operation,
        amount=Decimal("2000"), provider_cost=Decimal("30"),
        as_of=datetime(2026, 12, 3, tzinfo=timezone.utc))


def preview(mode, pricing=None):
    return preview_collection(pricing or priced(), merchant_id="merchant",
                              source_id="payment-1", mode=mode)


def test_direct_only_books_commission_receivable_preview():
    result = preview("provider_direct")
    assert [(l.account, l.debit, l.credit) for l in result.lines] == [
        ("gateway_fee_receivable", Decimal("20"), Decimal("0")),
        ("gateway_fee_revenue", Decimal("0"), Decimal("20"))]
    assert not result.posting_enabled


def test_custody_net_provider_cost_and_merchant_liability():
    result = preview("payfac_custody")
    assert [(l.account, l.debit, l.credit) for l in result.lines] == [
        ("provider_clearing", Decimal("1970"), Decimal("0")),
        ("merchant_payable", Decimal("0"), Decimal("1950")),
        ("gateway_fee_revenue", Decimal("0"), Decimal("20"))]
    assert all(l.account in ACCOUNT_DEFINITIONS for l in result.lines)
    assert result.reference == preview("payfac_custody").reference


def test_reject_wrong_scope_and_tampered_quote():
    p = priced()
    for bad in (replace(p, merchant_id="other"), replace(p, provider="mpesa"),
                replace(p, fees=replace(p.fees, commission=Decimal("99"))),
                replace(p, posting_enabled=True), priced("refund")):
        with pytest.raises(ValueError):
            preview("provider_direct", bad)
    with pytest.raises(ValueError):
        preview("unknown")


@pytest.mark.parametrize("provider",["iveri","IVERI"," iVeRi "])
def test_financial_effect_boundary_rejects_before_side_effects(provider):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from services.ledger import book_success, book_reversal, book_settlement_instruction
    from services.payments import apply_provider_result

    class NoDatabaseAccess:
        def __getattr__(self,name):
            raise AssertionError("Unexpected financial database access: "+name)

    db=NoDatabaseAccess()
    tx=SimpleNamespace(provider=provider,status="processing",confirmed_at=None)
    result=SimpleNamespace(status="succeeded")
    with pytest.raises(HTTPException) as exc:
        apply_provider_result(db,transaction=tx,result=result)
    assert exc.value.status_code==409
    assert tx.status=="processing" and tx.confirmed_at is None
    with pytest.raises(ValueError,match="iVeri financial posting"):
        book_success(db,tx)
    with pytest.raises(ValueError,match="iVeri financial posting"):
        book_reversal(db,reversal=SimpleNamespace(),transaction=tx)
    with pytest.raises(ValueError,match="iVeri financial posting"):
        book_settlement_instruction(db,SimpleNamespace(provider=provider))


def test_fixture_preview_cannot_be_posted_directly_or_under_provider_transaction_reference():
    from sqlalchemy import create_engine,select,func
    from sqlalchemy.orm import Session
    from database.base import Base
    from database.models import Merchant,Application,ProviderTransaction,JournalEntry,JournalLine,LedgerEntry,LedgerAccount
    from services.ledger import post_journal

    engine=create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        m=Merchant(name="iVeri ledger fixture",slug="iveri-ledger-fixture")
        db.add(m);db.flush()
        a=Application(merchant_id=m.id,name="Test",environment="test")
        db.add(a);db.flush()
        tx=ProviderTransaction(merchant_id=m.id,application_id=a.id,
            resource_type="payment_intent",resource_id="fixture-resource",
            provider="iveri",direction="inbound",amount=Decimal("20"),
            currency="LSL",status="succeeded",transaction_reference="IVERIFIXTURE",
            third_party_conversation_id="IVERI-FIXTURE-001")
        db.add(tx);db.flush()
        fixture=preview("provider_direct")
        kwargs=dict(merchant_id=m.id,application_id=a.id,source_id=tx.id,
            description="Synthetic approval",currency="LSL",
            lines=[(l.account,l.debit,l.credit,None) for l in fixture.lines])
        for source_type,reference in (
            ("iveri_collection","fixture"),
            ("provider_transaction",fixture.reference),
            ("provider_transaction","provider:"+tx.id),
        ):
            with pytest.raises(ValueError,match="iVeri financial posting"):
                post_journal(db,**kwargs,source_type=source_type,reference=reference)
        db.commit()
        for model in (JournalEntry,JournalLine,LedgerEntry,LedgerAccount):
            assert db.scalar(select(func.count()).select_from(model))==0
    engine.dispose()


from providers.iveri.accounting_lifecycle import Event, replay, fixed_lifecycle

def test_isolated_accounting_lifecycle_balances_and_keeps_principal_outside_platform():
    report=fixed_lifecycle()
    assert report==fixed_lifecycle()
    assert report["event_count"]==report["journal_count"]==5
    assert report["total_debit_minor"]==report["total_credit_minor"]==3700
    assert report["fee_receivable_minor"]==1500
    assert report["hypothetical_fee_revenue_minor"]==2500
    assert report["synthetic_fee_cash_minor"]==1000
    assert report["actual_recognized_revenue_minor"]==report["merchant_balance_effect_minor"]==0
    assert report["collections"]["synthetic-payment-1"]["refund_minor"]==50000
    assert report["collections"]["synthetic-payment-2"]["voided"] is True
    assert all(report[k] is False for k in ("provider_certified","payment_verified","settlement_verified",
        "execution_authorized","posting_enabled","live_enabled"))
    assert len(report["evidence_sha256"])==64
    assert all(j["reference"].startswith("iveri:synthetic:") for j in report["journals"])
    assert all(l["account"] not in {"merchant_payable","provider_clearing"} for j in report["journals"] for l in j["lines"])


def fixture_event(kind="collection",amount=10000,identity="synthetic-1",cost=0,original="synthetic-payment"):
    return Event(identity,kind,original,amount,cost)


def test_accounting_exact_duplicate_events_are_idempotent():
    original=fixture_event()
    refund=fixture_event("refund",5000,"synthetic-refund")
    receipt=fixture_event("fee_receipt",100,"synthetic-receipt")
    assert replay((original,refund,receipt))==replay((original,original,refund,refund,receipt,receipt))
    assert replay((original,refund,receipt))["fee_receivable_minor"]==500


@pytest.mark.parametrize("events",[
    (fixture_event("refund"),),
    (fixture_event(),fixture_event(amount=10001)),
    (fixture_event(),fixture_event(identity="synthetic-other")),
    (fixture_event(),fixture_event("refund",10001,"synthetic-refund")),
    (fixture_event(),fixture_event("refund",5000,"synthetic-refund"),fixture_event("refund",5001,"synthetic-refund-2")),
    (fixture_event(),fixture_event("fee_receipt",101,"synthetic-receipt")),
    (fixture_event(),fixture_event("fee_receipt",100,"synthetic-receipt",cost=1)),
    (fixture_event(),fixture_event("void_with_fee_waiver",9999,"synthetic-void")),
    (fixture_event(),fixture_event("refund",1,"synthetic-refund"),fixture_event("void_with_fee_waiver",10000,"synthetic-void")),
    (fixture_event(),fixture_event("fee_receipt",1,"synthetic-receipt"),fixture_event("void_with_fee_waiver",10000,"synthetic-void")),
    (fixture_event(),fixture_event("void_with_fee_waiver",10000,"synthetic-void"),fixture_event("refund",1,"synthetic-refund")),
    (fixture_event(),fixture_event("refund",1,"synthetic-refund",original="synthetic-other")),
    (replace(fixture_event(),confirm_synthetic=False),),
    (replace(fixture_event(),amount_minor=True),),
    (replace(fixture_event(),event_id="actual-payment"),),
])
def test_accounting_rejects_invalid_sequences(events):
    with pytest.raises(ValueError):
        replay(events)


def test_zero_commission_and_explicit_void_waiver():
    from providers.iveri.pricing import IVeriPricingPolicy
    original=fixture_event()
    void=fixture_event("void_with_fee_waiver",10000,"synthetic-void")
    report=replay((original,void),policy=IVeriPricingPolicy(card_collection_percent=Decimal("0")))
    assert report["journal_count"]==0 and report["fee_receivable_minor"]==0
    assert report["collections"]["synthetic-payment"]["voided"] is True
