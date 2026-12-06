"""Billing preview concurrency; never run on a non-test database."""
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from decimal import Decimal
from threading import Barrier

import pytest
from sqlalchemy import select, func, text
from database.models import Merchant, Application, JournalEntry, PaymentIntent
from database.models.iveri import IVeriTransactionDraft
from database.models.iveri_billing import IVeriBillingPreview, IVeriBillingReview
from database.session import SessionLocal, engine
from providers.iveri.draft_service import create_draft
from providers.iveri.pricing_store import freeze_fixture
from providers.iveri.billing_previews import prepare_billing_preview, retrieve_billing_preview
from providers.iveri.billing_reviews import submit_review, decide_review
from providers.iveri.billing_corrections import correct_preview

pytestmark=pytest.mark.skipif(
    os.environ.get("PG_FINANCIAL_CONCURRENCY_TEST")!="true" or engine.dialect.name!="postgresql",
    reason="Requires disposable PostgreSQL test mode")

MONTH=date(2020,2,1)
STAMP=datetime(2020,2,10,tzinfo=timezone.utc)
SUBMITTER="11111111-1111-4111-8111-111111111111"
REVIEWERS=("22222222-2222-4222-8222-222222222222","33333333-3333-4333-8333-333333333333")


@pytest.fixture
def billing_scope():
    with SessionLocal() as db:
        merchant=Merchant(name="Billing race",slug="billing-race")
        db.add(merchant);db.flush()
        app=Application(merchant_id=merchant.id,name="Test",environment="test")
        db.add(app);db.flush()
        scope=dict(merchant_id=merchant.id,application_id=app.id)
        draft=create_draft(db,**scope,key="one",reference="one",amount=Decimal("2000"))
        fee=freeze_fixture(db,**scope,draft_id=draft.id,provider_cost=Decimal("10"),as_of=STAMP)
        fee.created_at=STAMP
        did=draft.id
        db.commit()
        return scope,did


def race(operation,values):
    barrier=Barrier(2)
    def run(value):
        with SessionLocal() as db:
            db.execute(text("SET LOCAL lock_timeout = '5s'"))
            db.execute(text("SET LOCAL statement_timeout = '10s'"))
            barrier.wait(timeout=10)
            try:
                result=operation(db,value)
                db.commit()
                return ("ok",result)
            except ValueError as error:
                db.rollback()
                return ("rejected",str(error))
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(run,value) for value in values]
        return [job.result(timeout=20) for job in futures]


def assert_no_posting(db):
    assert db.scalar(select(func.count()).select_from(JournalEntry))==0
    assert db.scalar(select(func.count()).select_from(PaymentIntent))==0


def test_identical_month_preparation_is_single_record(billing_scope):
    scope,_=billing_scope
    results=race(lambda db,_:prepare_billing_preview(db,**scope,month=MONTH).id,(1,2))
    assert results[0]==results[1] and results[0][0]=="ok"
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(IVeriBillingPreview))==1
        result=retrieve_billing_preview(db,**scope,preview_id=results[0][1])
        assert result["revision"]==1 and result["quoted_commission_minor"]==2000
        assert result["billable_minor"]==0
        assert_no_posting(db)


def test_competing_independent_reviews_record_one_decision(billing_scope):
    scope,_=billing_scope
    with SessionLocal() as db:
        row=prepare_billing_preview(db,**scope,month=MONTH)
        pid=row.id
        submit_review(db,**scope,preview_id=pid,submitted_by=SUBMITTER)
        db.commit()
    results=race(lambda db,actor:decide_review(db,**scope,preview_id=pid,
        reviewed_by=actor,expected_version=0,reason="evidence_matched").state,REVIEWERS)
    assert sorted(x[0] for x in results)==["ok","rejected"]
    with SessionLocal() as db:
        row=db.get(IVeriBillingReview,pid)
        assert row.state=="reviewed" and row.version==1 and row.reviewed_by in REVIEWERS
        assert db.scalar(select(func.count()).select_from(IVeriBillingReview))==1
        assert_no_posting(db)


def test_competing_corrections_preserve_single_successor(billing_scope):
    scope,did=billing_scope
    with SessionLocal() as db:
        row=prepare_billing_preview(db,**scope,month=MONTH)
        pid,digest=row.id,row.evidence_sha256
        submit_review(db,**scope,preview_id=pid,submitted_by=SUBMITTER)
        db.get(IVeriTransactionDraft,did).state="cancelled"
        db.flush()
        decide_review(db,**scope,preview_id=pid,reviewed_by=REVIEWERS[0],
            expected_version=0,reason="history_changed")
        db.commit()
    args=dict(**scope,preview_id=pid,expected_digest=digest)
    results=race(lambda db,_:correct_preview(db,**args).id,(1,2))
    assert results[0]==results[1] and results[0][0]=="ok"
    with SessionLocal() as db:
        rows=db.scalars(select(IVeriBillingPreview).order_by(IVeriBillingPreview.revision)).all()
        assert len(rows)==2 and rows[0].id==pid and rows[1].supersedes_id==pid
        assert [row.revision for row in rows]==[1,2]
        assert rows[1].id==results[0][1] and rows[0].evidence_sha256==digest
        assert db.get(IVeriBillingReview,rows[1].id) is None
        assert retrieve_billing_preview(db,**scope,preview_id=pid)["statement"]["lines"][0]["state"]=="draft"
        assert retrieve_billing_preview(db,**scope,preview_id=rows[1].id)["statement"]["lines"][0]["state"]=="cancelled"
        assert_no_posting(db)


def test_rolled_back_preview_does_not_reserve_month(billing_scope):
    scope,_=billing_scope
    with SessionLocal() as db:
        prepare_billing_preview(db,**scope,month=MONTH)
        db.rollback()
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(IVeriBillingPreview))==0
        row=prepare_billing_preview(db,**scope,month=MONTH)
        assert row.revision==1
        db.commit()
        assert_no_posting(db)


def test_synthetic_invoice_concurrent_overpayment(billing_scope):
    from uuid import uuid4
    from providers.iveri.invoice_persistence import create_invoice, allocate_payment
    from database.models.iveri_invoice_rehearsal import IVeriSyntheticInvoice as Invoice, IVeriSyntheticInvoicePayment as Payment
    scope,_=billing_scope
    aid=scope["application_id"]
    with SessionLocal() as db:
        iid=create_invoice(db,aid,str(uuid4()),10000).id
        db.commit()
    keys=[str(uuid4()),str(uuid4())]
    results=race(lambda db,key:allocate_payment(db,aid,iid,key,6000).id,keys)
    assert sorted(x[0] for x in results)==["ok","rejected"]
    with SessionLocal() as db:
        row=db.get(Invoice,iid)
        assert row.paid_minor==6000 and row.billable_minor==0
        assert db.scalar(select(func.count()).select_from(Payment).where(Payment.invoice_id==iid))==1
        assert_no_posting(db)


def test_synthetic_invoice_concurrent_idempotency(billing_scope):
    from uuid import uuid4
    from providers.iveri.invoice_persistence import create_invoice, allocate_payment
    from database.models.iveri_invoice_rehearsal import IVeriSyntheticInvoice as Invoice, IVeriSyntheticInvoicePayment as Payment
    scope,_=billing_scope
    aid=scope["application_id"]
    key=str(uuid4())
    results=race(lambda db,_:create_invoice(db,aid,key,10000).id,(1,2))
    assert results[0]==results[1] and results[0][0]=="ok"
    iid=results[0][1]
    key=str(uuid4())
    results=race(lambda db,_:allocate_payment(db,aid,iid,key,4000).id,(1,2))
    assert results[0]==results[1] and results[0][0]=="ok"
    with SessionLocal() as db:
        assert db.get(Invoice,iid).paid_minor==4000
        assert db.scalar(select(func.count()).select_from(Payment).where(Payment.invoice_id==iid))==1
        assert_no_posting(db)
