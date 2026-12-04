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


def queue_setup(tmp_path, **changes):
    from providers.iveri.schedule_store import OfflineCollectionQueue
    engine=create_engine("sqlite:///"+str(tmp_path/"queue.iveri-rehearsal.sqlite"))
    store=OfflineCollectionQueue(engine)
    terms=dict(queue_id="q1",merchant_id="merchant",customer_id="customer",
        outstanding_minor=150000,allowance_minor=200000,maximum_minor=100000,
        partial_allowed=True,schedule=(("q-item-1",DAY,100000),
        ("q-item-2",date(2027,2,28),100000),("q-item-3",date(2027,3,31),100000)))
    terms.update(changes)
    store.create_queue(**terms)
    return engine,store


SCOPE=dict(queue_id="q1",merchant_id="merchant",customer_id="customer")


def queue_reserve(store, **changes):
    args=dict(**SCOPE,item_id="q-item-1",today=DAY,expected_version=0)
    args.update(changes)
    return store.reserve_due(**args)


def fixture_result(store, **changes):
    args=dict(**SCOPE,item_id="q-item-1",expected_version=1,outcome="paid",paid_minor=100000)
    args.update(changes)
    return store.record_fixture_outcome(**args)


def test_queue_persists_and_caps_final_installment(tmp_path):
    from providers.iveri.schedule_store import OfflineCollectionQueue
    engine,store=queue_setup(tmp_path)
    assert queue_reserve(store)
    engine.dispose()
    store=OfflineCollectionQueue(engine)
    assert not queue_reserve(store,expected_version=1)
    assert not queue_reserve(store,item_id="q-item-2",today=date(2027,2,28),expected_version=1)
    assert fixture_result(store)
    assert not fixture_result(store,expected_version=2)
    snapshot=store.snapshot(**SCOPE)
    assert snapshot["outstanding_minor"]==50000 and snapshot["allowance_minor"]==100000
    assert queue_reserve(store,item_id="q-item-2",today=date(2027,2,28),expected_version=2)
    assert store.snapshot(**SCOPE)["items"][1]["reserved_minor"]==50000
    assert not fixture_result(store,item_id="q-item-2",expected_version=3,paid_minor=50001)
    assert fixture_result(store,item_id="q-item-2",expected_version=3,paid_minor=50000)
    snapshot=store.snapshot(**SCOPE)
    assert snapshot["state"]=="settled" and snapshot["outstanding_minor"]==0
    assert snapshot["version"]==4
    assert not queue_reserve(store,item_id="q-item-3",today=date(2027,3,31),expected_version=4)
    assert not any(snapshot[k] for k in ("dispatch_enabled","posting_enabled","retry_authorized"))
    engine.dispose()


def test_queue_concurrent_claim_only_once(tmp_path):
    engine,store=queue_setup(tmp_path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:queue_reserve(store),range(2)))
    assert sorted(results)==[False,True]
    assert store.snapshot(**SCOPE)["version"]==1
    engine.dispose()


def test_unknown_blocks_future_and_unpaid_remains_on_review(tmp_path):
    engine,store=queue_setup(tmp_path)
    assert queue_reserve(store)
    assert fixture_result(store,outcome="unknown",paid_minor=0)
    assert not fixture_result(store,expected_version=2,outcome="unknown",paid_minor=0)
    assert not queue_reserve(store,item_id="q-item-2",today=date(2027,2,28),expected_version=2)
    assert not store.reduce_fixture_balance(**SCOPE,expected_version=2,outstanding_minor=0)
    assert fixture_result(store,expected_version=2,outcome="unpaid",paid_minor=0)
    row=store.snapshot(**SCOPE)
    assert row["state"]=="review" and row["outstanding_minor"]==150000
    assert not queue_reserve(store,item_id="q-item-2",today=date(2027,2,28),expected_version=3)
    assert store.reduce_fixture_balance(**SCOPE,expected_version=3,outstanding_minor=0)
    assert store.snapshot(**SCOPE)["state"]=="settled"
    engine.dispose()


def test_queue_revocation_keeps_pending_reconciliation(tmp_path):
    engine,store=queue_setup(tmp_path)
    assert not queue_reserve(store,merchant_id="other")
    assert not queue_reserve(store,customer_id="other")
    assert not queue_reserve(store,today=date(2027,2,1))
    with pytest.raises(LookupError):
        store.snapshot(**{**SCOPE,"customer_id":"other"})
    assert queue_reserve(store)
    assert store.revoke_queue(**SCOPE,expected_version=1)
    assert fixture_result(store,expected_version=2)
    assert store.snapshot(**SCOPE)["state"]=="revoked"
    assert not queue_reserve(store,item_id="q-item-2",today=date(2027,2,28),expected_version=3)
    engine.dispose()


def test_partial_permission_and_external_settlement(tmp_path):
    engine,store=queue_setup(tmp_path,outstanding_minor=50000,partial_allowed=False)
    assert not queue_reserve(store)
    assert store.snapshot(**SCOPE)["version"]==0
    assert not store.reduce_fixture_balance(**SCOPE,expected_version=0,outstanding_minor=50001)
    assert store.reduce_fixture_balance(**SCOPE,expected_version=0,outstanding_minor=0)
    assert not queue_reserve(store,expected_version=1)
    assert store.snapshot(**SCOPE)["state"]=="settled"
    engine.dispose()


def test_partial_simulated_payment_stops_automatic_continuation(tmp_path):
    engine,store=queue_setup(tmp_path)
    assert queue_reserve(store)
    assert fixture_result(store,paid_minor=25000)
    row=store.snapshot(**SCOPE)
    assert row["state"]=="review" and row["outstanding_minor"]==125000
    assert not queue_reserve(store,item_id="q-item-2",today=date(2027,2,28),expected_version=2)
    engine.dispose()


def test_due_discovery_is_read_only_scoped_and_rechecked(tmp_path):
    engine,store=queue_setup(tmp_path)
    report=store.due_candidates(**SCOPE,today=DAY)
    assert report["candidates"]==[{"item_id":"q-item-1","planned_minor":100000,
        "expected_version":0,"due_on":DAY.isoformat()}]
    assert report["source"]=="offline_fixture"
    assert not any(report[k] for k in ("dispatch_enabled","posting_enabled","retry_authorized"))
    assert store.due_candidates(**{**SCOPE,"merchant_id":"other"},today=DAY)["candidates"]==[]
    assert store.due_candidates(**{**SCOPE,"customer_id":"other"},today=DAY)["candidates"]==[]
    assert store.due_candidates(**SCOPE,today=date(2027,2,1))["candidates"]==[]
    assert store.snapshot(**SCOPE)["version"]==0
    assert queue_reserve(store)
    assert store.due_candidates(**SCOPE,today=DAY)["candidates"]==[]
    assert store.due_candidates(**SCOPE,today=date(2027,2,28))["candidates"]==[]
    assert fixture_result(store)
    report=store.due_candidates(**SCOPE,today=date(2027,2,28))
    assert report["candidates"][0]["planned_minor"]==50000
    assert report["candidates"][0]["expected_version"]==2
    assert store.reduce_fixture_balance(**SCOPE,expected_version=2,outstanding_minor=0)
    assert not queue_reserve(store,item_id="q-item-2",today=date(2027,2,28),expected_version=2)
    assert store.due_candidates(**SCOPE,today=date(2027,2,28))["candidates"]==[]
    engine.dispose()
