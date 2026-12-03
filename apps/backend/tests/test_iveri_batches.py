from dataclasses import replace
from datetime import date
from decimal import Decimal
from uuid import UUID

import pytest

from providers.iveri.cards import CardToken
from providers.iveri.config import IVeriTestConfig
from providers.iveri.recurring import MandateFixture
from providers.iveri.batches import BatchItem, prepare_batch

DAY = date(2027, 1, 31)
CERT = "11111111-1111-4111-8111-111111111111"
APP = "22222222-2222-4222-8222-222222222222"
INITIAL = "55555555-5555-4555-8555-555555555555"


def item(n):
    customer = f"customer-{n}"
    mandate = MandateFixture("merchant", customer, "synthetic-consent", INITIAL, APP,
                             CardToken(str(UUID(int=n+1)), "4242........4242", "1229"),
                             "LSL", Decimal("1500"), DAY, DAY, (DAY,))
    return BatchItem(f"installment-{n}", mandate, customer, Decimal("1500"),
                     DAY, f"ref-{n}", f"trace-{n}", Decimal("22.50"))


def plan(items):
    return prepare_batch(IVeriTestConfig(CERT, APP), merchant_id="merchant",
                         today=DAY, items=tuple(items))


def test_batch_totals():
    result = plan([item(1), item(2)])
    assert result.gross == Decimal("3000")
    assert result.commission == Decimal("30")
    assert result.provider_cost == Decimal("45")
    assert result.merchant_net == Decimal("2925")
    assert not result.dispatch_enabled
    assert len(result.items) == 2
    assert all(x.request["Transaction"]["Mode"] == "Test" for x in result.items)


@pytest.mark.parametrize("field", ["installment_id", "reference", "trace", "mandate"])
def test_duplicates(field):
    first, second = item(1), item(2)
    if field == "mandate":
        second = replace(second, mandate=replace(second.mandate, token=first.mandate.token))
    else:
        second = replace(second, **{field: getattr(first, field)})
    with pytest.raises(ValueError):
        plan([first, second])


def test_invalid_mandate_fails_entire_batch():
    second = item(2)
    for invalid in (replace(second, amount=Decimal("1501")),
                    replace(second, mandate=replace(second.mandate, revoked=True)),
                    replace(second, mandate=replace(second.mandate, merchant_id="other")),
                    replace(second, provider_cost=Decimal("-1"))):
        with pytest.raises(ValueError):
            plan([item(1), invalid])


def test_large_batch():
    result = plan(item(n) for n in range(5000))
    assert len(result.items) == 5000
    assert result.gross == Decimal("7500000")
    assert result.commission == Decimal("75000")


def test_empty_batch():
    with pytest.raises(ValueError):
        plan([])
