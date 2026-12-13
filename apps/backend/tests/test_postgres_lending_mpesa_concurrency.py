"""Race test only on the disposable PostgreSQL CI database."""
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from database.models import LendingMpesaRequest, Payout, CheckoutSession, ProviderTransaction, JournalEntry
from database.session import SessionLocal, engine
from main import app
from test_lending_mpesa_preflight import setup, terms
from test_lending_mpesa_requests import ROOT, headers

pytestmark = pytest.mark.skipif(
    os.environ.get("PG_FINANCIAL_CONCURRENCY_TEST") != "true" or engine.dialect.name != "postgresql",
    reason="Requires explicit disposable PostgreSQL test mode",
)


def race(company, variants):
    barrier = Barrier(2)
    def execute(pair):
        key, data = pair
        # Match the shared API fixture: no production bootstrap in race workers.
        client = TestClient(app)
        try:
            barrier.wait(timeout=10)
            r = client.post(ROOT+"/disbursement",headers=headers(company,key),json=data)
            return r.status_code, r.json()
        finally:
            client.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(execute,pair) for pair in variants]
        return [job.result(timeout=30) for job in jobs]


def confirm_one():
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(LendingMpesaRequest)) == 1
        for model in (Payout,CheckoutSession,ProviderTransaction,JournalEntry):
            assert db.scalar(select(func.count()).select_from(model)) == 0


def test_same_key_race_converges():
    a,_ = setup()
    body = terms(a,purpose="new_loan")
    results = race(a,[("race-lending-001",body),("race-lending-001",body)])
    assert [r[0] for r in results] == [201,201],results
    assert results[0][1]["id"] == results[1][1]["id"]
    confirm_one()


def test_different_references_same_loan_only_one_prepared():
    a,_ = setup()
    body = terms(a,purpose="new_loan")
    results = race(a,[("race-lending-001",body),("race-lending-002",{**body,"reference":"different-reference"})])
    assert sorted(r[0] for r in results) == [201,409],results
    confirm_one()
