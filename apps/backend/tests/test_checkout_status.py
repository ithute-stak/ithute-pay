from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from database.models import CheckoutSession, PaymentIntent
from routers.checkout import checkout_collection


def test_collection_scopes_and_reconciles_the_linked_intent():
    engine = create_engine("sqlite://")
    for model in (PaymentIntent, CheckoutSession):
        model.__table__.create(engine)
    ctx = SimpleNamespace(merchant=SimpleNamespace(id="m"), application=SimpleNamespace(id="a", environment="test"))
    common = dict(merchant_id="m", application_id="a", amount=100, currency="LSL", reference="INV1")
    with Session(engine) as db:
        session = CheckoutSession(**common, public_id="cs_sample", token="private")
        db.add(session)
        db.commit()
        assert checkout_collection("cs_sample", db, ctx)["payment"] is None
        intent = PaymentIntent(**common, public_id="pi_sample", customer_phone="private", status="succeeded")
        db.add(intent)
        db.flush()
        session.payment_intent_id = intent.id
        db.commit()
        result = checkout_collection("cs_sample", db, ctx)
        assert result["payment"]["id"] == "pi_sample"
        assert "private" not in str(result)
        ctx.application.id = "other"
        with pytest.raises(HTTPException) as error:
            checkout_collection("cs_sample", db, ctx)
        assert error.value.status_code == 404
        ctx.application.id = "a"
        intent.amount = 101
        db.commit()
        with pytest.raises(HTTPException) as error:
            checkout_collection("cs_sample", db, ctx)
        assert error.value.status_code == 409
