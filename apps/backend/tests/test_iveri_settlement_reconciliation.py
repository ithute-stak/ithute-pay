from dataclasses import replace
from decimal import Decimal
import pytest
from providers.iveri.reconciliation import CollectionRow
from providers.iveri.settlement_reconciliation import BankSettlementFixture, assess_direct_settlement

SCOPE=dict(merchant_id="merchant",acquirer="Nedbank-fixture",merchant_usn="000001",cycle="00001")
ROW=CollectionRow(**SCOPE,recon_reference="00000001",gross=Decimal("2000"),provider_cost=Decimal("30"))
BANK=BankSettlementFixture(**SCOPE,deposit_reference="deposit-1",amount=Decimal("1970"))


def run(expected=(ROW,),reported=(ROW,),deposits=(BANK,)):
    return assess_direct_settlement(**SCOPE,expected=expected,reported=reported,deposits=deposits)


def test_three_way_fixture_match_never_authorizes_posting():
    result=run()
    assert result["outcome"]=="matched_fixture"
    assert result["bank_total"]==Decimal("1970")
    assert result["bank_difference"]==0
    assert result["commission_billed_separately"]
    assert not result["settlement_verified"] and not result["posting_enabled"]


def test_equal_net_does_not_hide_wrong_transaction():
    other=replace(ROW,recon_reference="00000002")
    result=run(reported=(other,))
    assert result["bank_difference"]==result["transaction_net_difference"]==0
    assert result["transaction_discrepancies"]==2
    assert result["outcome"]=="review_required"


def test_missing_and_wrong_bank_deposit():
    assert "missing_bank_evidence" in run(deposits=())["reasons"]
    result=run(deposits=(replace(BANK,amount=Decimal("1969")),))
    assert result["bank_difference"]==Decimal("-1")
    assert "bank_net_mismatch" in result["reasons"]
    assert run(expected=(),reported=(),deposits=())["outcome"]=="review_required"


def test_duplicate_or_foreign_evidence_rejected():
    with pytest.raises(ValueError,match="Duplicate bank"):
        run(deposits=(BANK,BANK))
    with pytest.raises(ValueError,match="Cross-scope bank"):
        run(deposits=(replace(BANK,merchant_id="other"),))
    with pytest.raises(ValueError,match="Duplicate reconciliation"):
        run(reported=(ROW,ROW))
