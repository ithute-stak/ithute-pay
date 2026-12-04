"""Offline refund races on disposable PostgreSQL. Never use production."""
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import select, func, text
from database.models import Merchant, Application, CardRefundOriginal, CardRefundDraft, PaymentIntent, JournalEntry
from database.session import SessionLocal, engine
from services.card_refunds import register_original_fixture, reserve_refund, cancel_refund

pytestmark=pytest.mark.skipif(
    os.environ.get("PG_FINANCIAL_CONCURRENCY_TEST")!="true" or engine.dialect.name!="postgresql",
    reason="Requires explicit disposable PostgreSQL test mode")


def original():
    with SessionLocal() as db:
        merchant=Merchant(name="Refund race fixture",slug="refund-race-fixture")
        db.add(merchant);db.flush()
        app=Application(merchant_id=merchant.id,name="Refund race",environment="test")
        db.add(app);db.flush()
        args=dict(merchant_id=merchant.id,application_id=app.id)
        row=register_original_fixture(db,**args,reference="race-original",amount_minor=100000)
        args["original_id"]=row.id
        db.commit()
        return args


def race(actions):
    barrier=Barrier(2)
    def execute(action):
        with SessionLocal() as db:
            db.execute(text("SET LOCAL lock_timeout = '5s'"))
            db.execute(text("SET LOCAL statement_timeout = '10s'"))
            barrier.wait(timeout=10)
            try:
                row=action(db)
                identity=row.id
                db.commit()
                return ("ok",identity)
            except ValueError as exc:
                db.rollback()
                return ("rejected",str(exc))
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(execute,action) for action in actions]
        return [f.result(timeout=20) for f in futures]


def assert_balance(args, expected, count):
    with SessionLocal() as db:
        assert db.get(CardRefundOriginal,args["original_id"]).reserved_minor==expected
        rows=db.scalars(select(CardRefundDraft).where(CardRefundDraft.original_id==args["original_id"])).all()
        assert len(rows)==count
        assert sum(r.amount_minor for r in rows if r.state=="blocked")==expected
        assert db.scalar(select(func.count()).select_from(PaymentIntent))==0
        assert db.scalar(select(func.count()).select_from(JournalEntry))==0


def test_competing_refunds_cannot_exceed_original():
    args=original()
    outcomes=race([lambda db: reserve_refund(db,**args,key="first",amount_minor=70000),
                   lambda db: reserve_refund(db,**args,key="second",amount_minor=70000)])
    assert sorted(x[0] for x in outcomes)==["ok","rejected"]
    assert [x[1] for x in outcomes if x[0]=="rejected"]==["Refund exceeds available principal"]
    assert_balance(args,70000,1)


def test_identical_refund_replays_reserve_only_once():
    args=original()
    def reserve(db):
        return reserve_refund(db,**args,key="same",amount_minor=70000)
    outcomes=race([reserve,reserve])
    assert all(x[0]=="ok" for x in outcomes)
    assert outcomes[0][1]==outcomes[1][1]
    assert_balance(args,70000,1)


def test_parallel_cancellation_releases_balance_once():
    args=original()
    with SessionLocal() as db:
        row=reserve_refund(db,**args,key="cancel-me",amount_minor=70000)
        refund_id=row.id
        db.commit()
    def cancel(db):
        return cancel_refund(db,**args,refund_id=refund_id,expected_version=0)
    outcomes=race([cancel,cancel])
    assert sorted(x[0] for x in outcomes)==["ok","rejected"]
    assert [x[1] for x in outcomes if x[0]=="rejected"]==["Refund state or version conflict"]
    assert_balance(args,0,1)
    with SessionLocal() as db:
        row=db.get(CardRefundDraft,refund_id)
        assert row.state=="cancelled" and row.version==1


def test_refund_reservation_rollback_restores_principal():
    args=original()
    with SessionLocal() as db:
        reserve_refund(db,**args,key="rollback",amount_minor=100000)
        db.rollback()
    assert_balance(args,0,0)
    with SessionLocal() as db:
        reserve_refund(db,**args,key="replacement",amount_minor=100000)
        db.commit()
    assert_balance(args,100000,1)
