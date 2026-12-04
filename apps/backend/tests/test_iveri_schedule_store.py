from datetime import date
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor
import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError

from providers.iveri.schedule_store import OfflineScheduleStore

DAY = date(2027, 1, 31)


def setup(tmp_path):
    engine = create_engine("sqlite:///" + str(tmp_path / "test.iveri-rehearsal.sqlite"))
    store = OfflineScheduleStore(engine)
    store.create_draft(mandate_id="m1", merchant_id="merchant", customer_id="customer",
                       currency="LSL", maximum_amount=Decimal("1500"),
                       schedule=(("i1", DAY, Decimal("1500")),))
    return engine, store


def reserve(store, **overrides):
    args = dict(mandate_id="m1", merchant_id="merchant", customer_id="customer",
                installment_id="i1", today=DAY, expected_version=0)
    args.update(overrides)
    return store.reserve(**args)


def test_reservation_survives_reopening(tmp_path):
    engine, store = setup(tmp_path)
    assert reserve(store)
    engine.dispose()
    reopened = OfflineScheduleStore(engine)
    assert not reserve(reopened)
    assert not reserve(reopened, expected_version=1)


def test_concurrent_reservation_only_once(tmp_path):
    engine, store = setup(tmp_path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: reserve(store), range(2)))
    assert sorted(results) == [False, True]
    engine.dispose()


def test_scope_date_and_revocation(tmp_path):
    engine, store = setup(tmp_path)
    assert not reserve(store, merchant_id="wrong")
    assert not reserve(store, customer_id="wrong")
    assert not reserve(store, today=date(2027, 2, 1))
    assert store.revoke(mandate_id="m1", merchant_id="merchant", customer_id="customer")
    assert not reserve(store, expected_version=1)
    engine.dispose()


def test_duplicate_due_date_rolls_back(tmp_path):
    engine, store = setup(tmp_path)
    with pytest.raises(IntegrityError):
        store.create_draft(mandate_id="m2", merchant_id="merchant", customer_id="customer",
                           currency="LSL", maximum_amount=Decimal("1500"),
                           schedule=(("i2", DAY, Decimal("100")), ("i3", DAY, Decimal("100"))))
    store.create_draft(mandate_id="m2", merchant_id="merchant", customer_id="customer",
                       currency="LSL", maximum_amount=Decimal("1500"),
                       schedule=(("i2", DAY, Decimal("100")),))
    engine.dispose()


def test_reject_non_rehearsal_database(tmp_path):
    engine = create_engine("sqlite:///" + str(tmp_path / "normal.sqlite"))
    with pytest.raises(ValueError):
        OfflineScheduleStore(engine)
    engine.dispose()
