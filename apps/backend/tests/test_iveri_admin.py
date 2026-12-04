import json
import pytest
from sqlalchemy.exc import IntegrityError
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
from services.crypto_service import decrypt_local_secret, encrypt_local_secret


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
        readiness_url = url + "/readiness"
        release_url = url + "/release-assessment"
        actor.role = "developer"
        assert client.put(url, json=data).status_code == 403
        assert client.get(readiness_url).status_code == 403
        assert client.get(release_url).status_code == 403
        actor.role = "platform_admin"
        assert client.put(url.replace(aid,bid), json=data).status_code == 404
        assert client.get(readiness_url.replace(aid,bid)).status_code == 404
        assert client.get(release_url.replace(aid,bid)).status_code == 404
        assert not client.get(release_url).json()["local_configuration_ready"]
        initial = client.get(readiness_url)
        assert initial.status_code == 200 and initial.json()["local_ready"] is False
        assert initial.json()["checks"]["configuration_scope"] == "blocked"
        r = client.put(url, json={**data, "certificate_id":"invalid", "unexpected":"private-sentinel"})
        assert r.status_code == 422 and "private-sentinel" not in r.text
        r = client.put(url, json=data)
        assert r.status_code == 200, r.text
        assert not r.json()["dispatch_enabled"] and r.json()["has_credentials"]
        assert r.json()["configuration_isolated"] is True
        assert data["digest_secret"] not in r.text
        assert r.headers["cache-control"] == "no-store"
        readiness = client.get(readiness_url)
        assert readiness.status_code == 200 and readiness.headers["cache-control"] == "no-store"
        result = readiness.json()
        assert result["local_ready"] is True
        assert all(v == "pass" for v in result["checks"].values())
        assert all(v == "unverified" for v in result["external_requirements"].values())
        assert all(result[k] is False for k in ("network_ready","dispatch_enabled","posting_enabled","live_enabled"))
        assert all(v not in readiness.text for v in data.values())
        with Session(engine) as db:
            row = db.scalar(select(ProviderConfiguration))
            assert not row.enabled and row.mode == "disabled"
            assert data["digest_secret"] not in row.api_key_ciphertext
            assert json.loads(decrypt_local_secret(row.api_key_ciphertext)) == {**data, "schema":1, "provider":"iveri", "environment":"sandbox", "merchant_id":mid, "application_id":aid}
            assert data["digest_secret"] not in str(db.scalar(select(AuditLog)).metadata_json)
            original = row.api_key_ciphertext
            unsealed = json.loads(decrypt_local_secret(original))
            row.api_key_ciphertext = encrypt_local_secret(json.dumps({**unsealed,"merchant_id":"another-merchant"}))
            db.commit()
        bad = client.get(readiness_url).json()
        assert bad["local_ready"] is False and bad["checks"]["scoped_credentials"] == "blocked"
        with Session(engine) as db:
            row = db.scalar(select(ProviderConfiguration))
            row.api_key_ciphertext = original
            db.commit()
            row.enabled = True
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()
        assert client.get(url).json()["configuration_isolated"] is True
        assert client.get(readiness_url).json()["checks"]["dispatch_disabled"] == "pass"
        with monkeypatch.context() as patch:
            patch.setattr(settings,"DATA_ENCRYPTION_KEY","")
            no_key = client.get(readiness_url).json()
            assert no_key["local_ready"] is False and no_key["checks"]["dedicated_encryption_key"] == "blocked"
        cert_url = url + "/certification"
        evidence = {"requirement":"lsl_currency_support","evidence_sha256":"a"*64}
        submitted = client.post(cert_url,json=evidence)
        assert submitted.status_code == 201, submitted.text
        record = submitted.json()
        assert record["status"] == "submitted" and record["provider_certified"] is False
        assert client.post(cert_url,json=evidence).status_code == 409
        review_url = cert_url + "/" + record["id"] + "/review"
        assert client.post(review_url,json={"decision":"reviewed"}).status_code == 409
        actor.id = "independent-reviewer"
        reviewed = client.post(review_url,json={"decision":"reviewed"})
        assert reviewed.status_code == 200, reviewed.text
        assert reviewed.json()["status"] == "reviewed"
        assert all(reviewed.json()[k] is False for k in ("provider_certified","dispatch_enabled","posting_enabled"))
        assert client.get(cert_url).json()[0]["current_revision"] is True
        checked=client.get(readiness_url).json()
        assert checked["current_revision_evidence"]["lsl_currency_support"]=={"submitted":0,"reviewed":1,"rejected":0}
        assert checked["provider_certified"] is False and checked["test_transaction_authorized"] is False
        assert checked["external_requirements"]["lsl_currency_support"]=="unverified"
        release=client.get(release_url)
        assert release.status_code==200 and release.headers["cache-control"]=="no-store"
        assessment=release.json()
        assert assessment["local_configuration_ready"] and assessment["local_blockers"]==[]
        assert assessment["release_decision"]=="no_go"
        assert all(assessment[k] is False for k in ("provider_certified","test_transaction_authorized","dispatch_enabled","posting_enabled","live_enabled"))
        blockers={b["requirement"]:b for b in assessment["external_blockers"]}
        assert len(blockers)==16 and all(b["externally_verified"] is False for b in blockers.values())
        for requirement in ("acquirer_3ds_and_card_not_present_policy","pci_dss_and_incident_response_assessment",
                "transaction_retention_and_dispute_controls","lesotho_multi_merchant_acquiring_authority"):
            assert blockers[requirement]["internal_state"]=="external_assessment_required"
        assert blockers["lsl_currency_support"]["internal_state"]=="internally_reviewed_only"
        assert all(v not in release.text for v in data.values())
        with Session(engine) as db:
            db.get(Application,aid).status="inactive"
            db.commit()
        inactive=client.get(readiness_url).json()
        assert inactive["checks"]["active_test_application"]=="blocked" and not inactive["local_ready"]
        assert client.post(cert_url,json=evidence).status_code==409
        assert client.put(url,json=data).status_code==409
        with Session(engine) as db:
            db.get(Application,aid).status="active"
            db.commit()
        with Session(engine) as db:
            row=db.scalar(select(ProviderConfiguration))
            row.service_provider_code="legacy-code"
            row.origin="legacy-origin"
            row.public_key="legacy-key"
            db.commit()
        assert client.put(url,json=data).status_code == 200
        with Session(engine) as db:
            row=db.scalar(select(ProviderConfiguration))
            assert row.service_provider_code is None and row.origin is None and row.public_key is None
        assert client.get(cert_url).json()[0]["current_revision"] is False
        assert client.get(readiness_url).json()["current_revision_evidence"]["lsl_currency_support"]=={"submitted":0,"reviewed":0,"rejected":0}
        assert next(b for b in client.get(release_url).json()["external_blockers"] if b["requirement"]=="lsl_currency_support")["internal_state"]=="evidence_missing"
        assert client.get(readiness_url).json()["external_requirements"]["lsl_currency_support"] == "unverified"
        assert client.delete(url).json()["has_credentials"] is False
        assert client.post(cert_url,json=evidence).status_code == 409
        revoked = client.get(readiness_url).json()
        assert revoked["local_ready"] is False and revoked["checks"]["scoped_credentials"] == "blocked"
    engine.dispose()
