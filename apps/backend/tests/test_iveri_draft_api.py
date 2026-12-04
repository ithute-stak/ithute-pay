from types import SimpleNamespace
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from sqlalchemy.orm import Session
from database.base import Base
from database.models import Merchant, Application, IVeriTransactionDraft
from database.session import get_db
from core.access_control import merchant_context
from routers.iveri_drafts import router


def test_draft_api_scope_and_lifecycle():
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine, tables=[Merchant.__table__, Application.__table__,
                                             IVeriTransactionDraft.__table__])
    with Session(engine) as db:
        m = Merchant(name="Synthetic", slug="api-fixture")
        db.add(m); db.flush()
        a = Application(merchant_id=m.id, name="Test", environment="test")
        b = Application(merchant_id=m.id, name="Other", environment="test")
        db.add_all([a,b]); db.commit()
        mid, aid, bid = m.id, a.id, b.id
    ctx = SimpleNamespace(merchant=SimpleNamespace(id=mid),
        application=SimpleNamespace(id=aid, environment="test"),
        api_key=SimpleNamespace(prefix="ipb_test_fixture", scopes=["iveri:drafts"]))
    app = FastAPI()
    app.include_router(router)
    def session():
        with Session(engine) as db:
            yield db
    app.dependency_overrides[get_db] = session
    app.dependency_overrides[merchant_context] = lambda: ctx
    with TestClient(app) as client:
        url = "/iveri/drafts"
        headers = {"Idempotency-Key": "key-1"}
        data = {"reference": "ref-1", "amount": "2000.00"}
        r = client.post(url, json=data, headers=headers)
        assert r.status_code == 200, r.text
        draft = r.json()
        assert not draft["dispatch_enabled"]
        assert client.post(url, json=data, headers=headers).json()["id"] == draft["id"]
        assert client.post(url, json={**data,"amount":"1"}, headers=headers).status_code == 409
        path = url + "/" + draft["id"]
        assert client.get(path).status_code == 200
        assert client.post(path+"/transition", json={"version":0,"target":"review"}).status_code == 200
        assert client.post(path+"/transition", json={"version":0,"target":"cancelled"}).status_code == 409
        ctx.application.id = bid
        assert client.get(path).status_code == 404
        assert client.get(url).json() == []
        ctx.api_key.scopes = ["*"]
        assert client.get(url).status_code == 403
        ctx.api_key.scopes = ["iveri:drafts"]
        ctx.application.environment = "live"
        assert client.get(url).status_code == 403
    engine.dispose()
