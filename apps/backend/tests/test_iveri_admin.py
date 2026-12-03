import json
from types import SimpleNamespace
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from database.base import Base
from database.models import Merchant, Application, ProviderConfiguration, AuditLog
from database.session import get_db
from core.access_control import get_current_active_user
from routers.iveri_admin import router
from database.config.config import settings
from services.crypto_service import decrypt_local_secret


def test_admin_credential_lifecycle(monkeypatch):
    monkeypatch.setattr(settings, "DATA_ENCRYPTION_KEY", "synthetic-test-encryption-key-only-12345")
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        m = Merchant(name="Synthetic", slug="iveri-admin-fixture")
        db.add(m); db.flush()
        a = Application(merchant_id=m.id, name="Test", environment="test")
        b = Application(merchant_id=m.id, name="Live", environment="live")
        db.add_all([a,b]); db.commit()
        mid, aid, bid = m.id, a.id, b.id
    app = FastAPI()
    app.include_router(router)
    def session():
        with Session(engine) as db:
            yield db
    actor = SimpleNamespace(id="synthetic-admin", role="platform_admin")
    app.dependency_overrides[get_db] = session
    app.dependency_overrides[get_current_active_user] = lambda: actor
    url = f"/admin/iveri/merchants/{mid}/applications/{aid}"
    data = {"certificate_id":"11111111-1111-4111-8111-111111111111",
            "test_application_id":"22222222-2222-4222-8222-222222222222",
            "digest_secret":"synthetic-secret-not-real"}
    with TestClient(app) as client:
        actor.role = "developer"
        assert client.put(url, json=data).status_code == 403
        actor.role = "platform_admin"
        assert client.put(url.replace(aid,bid), json=data).status_code == 404
        r = client.put(url, json={**data, "certificate_id":"invalid", "unexpected":"private-sentinel"})
        assert r.status_code == 422 and "private-sentinel" not in r.text
        r = client.put(url, json=data)
        assert r.status_code == 200, r.text
        assert not r.json()["dispatch_enabled"] and r.json()["has_credentials"]
        assert data["digest_secret"] not in r.text
        assert r.headers["cache-control"] == "no-store"
        with Session(engine) as db:
            row = db.scalar(select(ProviderConfiguration))
            assert not row.enabled and row.mode == "disabled"
            assert data["digest_secret"] not in row.api_key_ciphertext
            assert json.loads(decrypt_local_secret(row.api_key_ciphertext)) == {**data, "schema":1, "provider":"iveri", "environment":"sandbox", "merchant_id":mid, "application_id":aid}
            assert data["digest_secret"] not in str(db.scalar(select(AuditLog)).metadata_json)
        assert client.delete(url).json()["has_credentials"] is False
    engine.dispose()
