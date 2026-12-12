"""Synthetic identities only. No gateway or external storage."""
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from core.access_control import get_current_active_user
from database.base import Base
from database.config.config import settings
from database.models import Application, AuditLog, Merchant
from database.models.iveri import IVeriEnvironmentProfile
from database.session import get_db
from providers.iveri import connectivity_probe, environment_profiles as profiles
from routers.iveri_admin import router


def test_sandbox_enrollment(monkeypatch):
    monkeypatch.setattr(settings, "DATA_ENCRYPTION_KEY", "synthetic-sandbox-fixture-key-only-00001")
    monkeypatch.setattr(settings, "IVERI_SANDBOX_READONLY_ENABLED", True)
    network = []
    monkeypatch.setattr(connectivity_probe, "legacy_test_enquiry", lambda *a, **kw: network.append(True))
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        merchant = Merchant(name="Fixture", slug="enrollment")
        other = Merchant(name="Other", slug="other")
        db.add_all([merchant, other])
        db.flush()
        test = Application(merchant_id=merchant.id, name="Test", environment="test")
        live = Application(merchant_id=merchant.id, name="Live", environment="live")
        db.add_all([test, live])
        db.commit()
        mid, oid, aid, lid = merchant.id, other.id, test.id, live.id

    api = FastAPI()
    api.include_router(router)

    def session():
        with Session(engine) as db:
            yield db

    actor = SimpleNamespace(id="test-admin", role="developer")
    api.dependency_overrides[get_db] = session
    api.dependency_overrides[get_current_active_user] = lambda: actor
    base = f"/admin/iveri/merchants/{mid}/applications"
    path = f"{base}/{aid}/environment-profiles/sandbox"
    production = f"{base}/{lid}/environment-profiles/production"
    app_id = "22222222-2222-4222-8222-222222222222"
    group = "0000123456"
    draft = dict(expected_version=0, test_application_id=app_id, user_group=group, confirm_test_application=True)
    certificate = "11111111-1111-4111-8111-111111111111"
    full = dict(expected_version=0, provider_application_id=app_id, certificate_id=certificate, authentication="legacy")
    complete = dict(expected_version=1, use_saved_test_ids=True, certificate_id=certificate, authentication="legacy")
    with TestClient(api) as client:
        assert client.put(path, json=draft).status_code == 403
        actor.role = "platform_admin"
        assert client.put(path.replace(mid, oid), json=draft).status_code == 404
        assert client.put(production, json=draft).status_code == 409
        assert client.put(path.replace(aid, lid), json=draft).status_code == 404
        assert client.put(path, json={**complete, "expected_version": 0}).status_code == 409
        for change in ({"confirm_test_application": False}, {"user_group": "1e5"},
                       {"test_application_id": "0" * 32}, {"certificate_id": certificate},
                       {"password": "private-test-value"}, {"provider_application_id": app_id}):
            denied = client.put(path, json={**draft, **change})
            assert denied.status_code == 422
            assert all(value not in denied.text for value in (app_id, group, "private-test-value"))
        with monkeypatch.context() as patch:
            patch.setattr(settings, "DATA_ENCRYPTION_KEY", "")
            assert client.put(path, json=draft).status_code == 409
        response = client.put(path, json=draft)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        assert app_id not in response.text and group not in response.text
        status = response.json()
        assert client.get(path).json() == status
        assert status["version"] == 1 and status["state"] == "certificate_pending"
        assert status["activation_decision"] == "no_go"
        assert status["local_checks"]["credential_format"] == "blocked"
        assert status["local_checks"]["staged_profile"] == "blocked"
        assert all(status[k] is False for k in ("configuration_valid", "reporting_configured",
                   "authentication_verified", "dispatch_enabled", "posting_enabled", "live_enabled"))
        with Session(engine) as db:
            row = db.get(IVeriEnvironmentProfile, aid)
            assert app_id not in row.ciphertext and group not in row.ciphertext
            audit = db.scalar(select(AuditLog).where(AuditLog.action == "iveri.environment_profile.pending_certificate"))
            assert audit and all(value not in str(audit.metadata_json) for value in (app_id, group))
            assert not profiles.summary(row, "sandbox", oid)["configuration_valid"]
            assert profiles.summary(row, "sandbox", oid)["state"] != "certificate_pending"
        assert client.put(path, json=draft).status_code == 409
        assert client.put(path, json={**draft, "expected_version": 1}).status_code == 409
        assert client.put(production, json=full).status_code == 409
        assert client.put(path, json={**full, "expected_version": 1}).status_code == 409
        rehearsal = dict(expected_version=1, confirm_offline_only=True)
        assert client.post(path + "/authentication-rehearsal", json=rehearsal).status_code == 409
        enquiry = dict(expected_version=1, reference="offline-check", confirm_acquirer_test_application=True,
                       confirm_legacy_authentication=True, confirm_readonly_only=True)
        assert client.post(path + "/gateway-enquiry", json=enquiry).status_code == 409
        assert network == []
        suite = client.post(path + "/transaction-suite", json={"confirm_synthetic_only": True}).json()
        assert suite["passed"] == suite["total"] == 11 and suite["network_request_sent"] is False
        assert client.put(path, json={**complete, "expected_version": 0}).status_code == 409
        assert client.put(path, json={**complete, "provider_application_id": app_id}).status_code == 422
        assert client.put(path, json={**complete, "authentication": "digest"}).status_code == 422
        reporting = dict(username="test-user", password="test-password", acquirer="Nedbank", merchant_usn="012345")
        result = client.put(path, json={**complete, "reporting": reporting})
        assert result.status_code == 200, result.text
        assert all(value not in result.text for value in (group, app_id, certificate, "test-password"))
        assert result.json()["configuration_valid"] and result.json()["reporting_configured"]
        assert result.json()["version"] == 2 and result.json()["state"] == "staged"
        with Session(engine) as db:
            stored = profiles._decode(db.get(IVeriEnvironmentProfile, aid), mid)
            assert str(stored.provider_application_id) == app_id and stored.reporting.user_group == group
            assert stored.reporting.password.get_secret_value() == "test-password"
        assert client.put(path, json={**draft, "expected_version": 2}).status_code == 409
        assert client.post(path + "/revoke", json={"expected_version": 2}).status_code == 200
        assert client.put(path, json={**draft, "expected_version": 3}).status_code == 200
        assert client.post(path + "/revoke", json={"expected_version": 4}).json()["state"] == "revoked"
        assert client.put(path, json={**complete, "expected_version": 5}).status_code == 409
        with Session(engine) as db:
            assert db.get(IVeriEnvironmentProfile, aid).ciphertext == ""
        assert network == []
    engine.dispose()
