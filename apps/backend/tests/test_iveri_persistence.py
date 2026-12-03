import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from database.models import Merchant, Application
from database.models.iveri import IVeriTransactionDraft
from database.base import Base


def test_persistent_constraints():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[Merchant.__table__, Application.__table__,
                                             IVeriTransactionDraft.__table__])
    with Session(engine) as db:
        merchant = Merchant(name="Synthetic merchant", slug="synthetic-iveri")
        db.add(merchant)
        db.flush()
        app = Application(merchant_id=merchant.id, name="Rehearsal", environment="test")
        db.add(app)
        db.flush()
        app_id = app.id
        def draft(**changes):
            fields = dict(application_id=app_id, idempotency_key="key-1", reference="ref-1",
                          amount_minor=200000, currency="LSL", state="draft", version=0)
            fields.update(changes)
            return IVeriTransactionDraft(**fields)
        db.add(draft())
        db.commit()
        for changes in ({"reference":"ref-2"}, {"idempotency_key":"key-2"},
                        {"idempotency_key":"key-2","reference":"ref-2","state":"succeeded"},
                        {"idempotency_key":"key-2","reference":"ref-2","amount_minor":0}):
            db.add(draft(**changes))
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()
    engine.dispose()
