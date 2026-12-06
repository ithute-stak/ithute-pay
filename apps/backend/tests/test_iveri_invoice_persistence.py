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
