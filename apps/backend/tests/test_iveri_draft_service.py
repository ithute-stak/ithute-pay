from decimal import Decimal
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from database.base import Base
from database.models import Merchant, Application, IVeriTransactionDraft
from providers.iveri.draft_service import create_draft, transition


def test_draft_lifecycle():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[Merchant.__table__, Application.__table__,
                                             IVeriTransactionDraft.__table__])
    with Session(engine) as db:
        m = Merchant(name="Synthetic", slug="draft-service")
        db.add(m)
        db.flush()
        a = Application(merchant_id=m.id, name="Test", environment="test")
        db.add(a)
        db.flush()
        scope = dict(merchant_id=m.id, application_id=a.id)
        args = dict(**scope, key="key-1", reference="ref-1", amount=Decimal("2000"))
        row = create_draft(db, **args)
        assert create_draft(db, **args).id == row.id
        with pytest.raises(ValueError):
            create_draft(db, **{**args, "amount": Decimal("1")})
        with pytest.raises(ValueError):
            create_draft(db, **{**args, "key": "other"})
        with pytest.raises(ValueError):
            create_draft(db, **{**args, "merchant_id": "other"})
        tx = dict(**scope, draft_id=row.id, expected_version=0, target="review")
        assert transition(db, **tx)
        assert not transition(db, **tx)
        assert not transition(db, **{**tx, "merchant_id": "other", "expected_version": 1, "target": "cancelled"})
        assert transition(db, **{**tx, "expected_version": 1, "target": "cancelled"})
        assert not transition(db, **{**tx, "expected_version": 2})
        with pytest.raises(ValueError):
            transition(db, **{**tx, "target": "succeeded"})
        db.commit()
    engine.dispose()
