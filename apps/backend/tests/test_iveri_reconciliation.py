from dataclasses import replace
from decimal import Decimal
import pytest

from providers.iveri.reconciliation import CollectionRow, reconcile

ROW = CollectionRow("merchant", "Nedbank-fixture", "000001", "00001", "00000001",
                    Decimal("2000"), Decimal("30"))


def run(expected, reported):
    return reconcile(merchant_id=ROW.merchant_id, acquirer=ROW.acquirer,
                     merchant_usn=ROW.merchant_usn, cycle=ROW.cycle,
                     expected=tuple(expected), reported=tuple(reported))


def test_matched_and_net():
    result = run([ROW], [ROW])
    assert result.findings[0].status == "matched_fixture"
    assert result.expected_net == result.reported_net == Decimal("1970")
    assert result.difference == 0
    assert not result.posting_enabled


@pytest.mark.parametrize("reported,status,difference", [
    ([], "missing_provider_payment", "-1970"),
    ([replace(ROW, gross=Decimal("1900"))], "principal_mismatch", "-100"),
    ([replace(ROW, provider_cost=Decimal("35"))], "provider_fee_mismatch", "-5"),
])
def test_discrepancies(reported, status, difference):
    result = run([ROW], reported)
    assert result.findings[0].status == status
    assert result.difference == Decimal(difference)


def test_unexpected_payment():
    assert run([], [ROW]).findings[0].status == "unexpected_provider_payment"


def test_duplicate_and_scope_rejected():
    with pytest.raises(ValueError):
        run([ROW], [ROW, ROW])
    for bad in (replace(ROW, merchant_id="other"), replace(ROW, cycle="00002"),
                replace(ROW, merchant_usn="000002")):
        with pytest.raises(ValueError):
            run([ROW], [bad])
