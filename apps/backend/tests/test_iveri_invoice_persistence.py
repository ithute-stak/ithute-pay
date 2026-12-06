from uuid import uuid4
import pytest
from sqlalchemy import create_engine, event, select, func
from sqlalchemy.orm import Session
from database.base import Base
from database.models import Merchant, Application, JournalEntry, PaymentIntent
from database.models.iveri_invoice_rehearsal import IVeriSyntheticInvoice as Invoice, IVeriSyntheticInvoicePayment as Payment
from providers.iveri.invoice_persistence import create_invoice, allocate_payment


def ref():
    return str(uuid4())


def test_persistent_invoice_lifecycle(tmp_path):
    engine = create_engine("sqlite:///" + str(tmp_path / "invoices.db"))
    @event.listens_for(engine, "connect")
    def foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        m = Merchant(name="Fixture", slug="invoice-fixture")
        n = Merchant(name="Other", slug="invoice-other")
        db.add_all([m, n])
        db.flush()
        a = Application(merchant_id=m.id, name="Test", environment="test")
        b = Application(merchant_id=n.id, name="Other", environment="test")
        db.add_all([a, b])
        db.flush()
        aid, bid = a.id, b.id
        key = ref()
        invoice = create_invoice(db, aid, key, 10000)
        iid = invoice.id
        assert create_invoice(db, aid, key, 10000).id == iid
        with pytest.raises(ValueError):
            create_invoice(db, aid, key, 20000)
        db.commit()
    with Session(engine) as db:
        key = ref()
        p = allocate_payment(db, aid, iid, key, 6000)
        assert allocate_payment(db, aid, iid, key, 6000).id == p.id
        for scope, payment_ref, amount in [(aid, key, 5000), (aid, ref(), 5000), (bid, ref(), 1000)]:
            with pytest.raises(ValueError):
                allocate_payment(db, scope, iid, payment_ref, amount)
        assert db.get(Invoice, iid).paid_minor == 6000
        allocate_payment(db, aid, iid, ref(), 4000)
        db.commit()
    with Session(engine) as db:
        invoice = db.get(Invoice, iid)
        assert invoice.paid_minor == invoice.total_minor == 10000
        assert invoice.billable_minor == 0
        assert db.scalar(select(func.count()).select_from(Payment)) == 2
        assert db.scalar(select(func.count()).select_from(JournalEntry)) == 0
        assert db.scalar(select(func.count()).select_from(PaymentIntent)) == 0
    engine.dispose()


def test_competing_allocations(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    engine = create_engine("sqlite:///" + str(tmp_path / "race.db"), connect_args={"timeout": 15})
    @event.listens_for(engine, "connect")
    def configure(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        merchant = Merchant(name="Race", slug="invoice-race")
        db.add(merchant)
        db.flush()
        app = Application(merchant_id=merchant.id, name="Test", environment="test")
        db.add(app)
        db.flush()
        aid = app.id
        iid = create_invoice(db, aid, ref(), 10000).id
        db.commit()
    barrier = Barrier(2, timeout=10)
    def worker():
        with Session(engine) as db:
            # SQLite has no row-level FOR UPDATE. Acquire its write lock
            # before reading to exercise the serialized transaction path.
            barrier.wait()
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
            try:
                allocate_payment(db, aid, iid, ref(), 6000)
                db.commit()
                return "accepted"
            except ValueError:
                db.rollback()
                return "rejected"
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: worker(), range(2)))
    assert sorted(results) == ["accepted", "rejected"]
    with Session(engine) as db:
        assert db.get(Invoice, iid).paid_minor == 6000
        assert db.scalar(select(func.count()).select_from(Payment)) == 1
    engine.dispose()


def test_invoice_api_scope_and_role_guards():
    from types import SimpleNamespace
    from uuid import UUID
    from fastapi import HTTPException
    from routers.merchant_network_admin import _network_admin
    from routers.iveri_invoice_rehearsal import list_invoices, prepare, payment, Amount
    from pydantic import ValidationError
    for role in ("merchant_admin", "finance", "support", "developer"):
        with pytest.raises(HTTPException) as error:
            _network_admin(SimpleNamespace(role=role))
        assert error.value.status_code == 403
    admin = SimpleNamespace(role="platform_admin", id=ref())
    assert _network_admin(admin) is admin
    for value in (0, -1, True, "100", 1000000000000):
        with pytest.raises(ValidationError):
            Amount(reference=ref(), amount_minor=value)
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        m = Merchant(name="API fixture", slug="api-invoice-fixture")
        n = Merchant(name="Other API fixture", slug="api-invoice-other")
        db.add_all([m,n]); db.flush()
        a = Application(merchant_id=m.id, name="Test", environment="test")
        db.add(a); db.flush()
        mid, nid, aid = UUID(m.id), UUID(n.id), UUID(a.id)
        data = Amount(reference=ref(), amount_minor=10000)
        for operation in (
            lambda: list_invoices(nid, aid, db, admin),
            lambda: prepare(nid, aid, data, db, admin),
            lambda: payment(nid, aid, uuid4(), data, db, admin),
        ):
            with pytest.raises(HTTPException) as error:
                operation()
            assert error.value.status_code == 404
        assert db.scalar(select(func.count()).select_from(Invoice)) == 0
        assert db.scalar(select(func.count()).select_from(Payment)) == 0
    engine.dispose()
