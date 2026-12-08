"""Independent merchant routing: no network requests or real credentials."""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from database.models import Application, Merchant, PlatformMerchantSettings, ProviderConfiguration, TenantProviderAccount
from database.session import SessionLocal
from integrations import registry
from services.tenant_routing import provider_for_resource


def merchant(db, name, environment="test"):
    row = Merchant(name=name, slug=name)
    db.add(row)
    db.flush()
    app = Application(merchant_id=row.id, name=name, environment=environment)
    db.add(app)
    db.flush()
    return row, app


def profile(db, row, app, code, *, enabled=True, environment="sandbox", mode="live"):
    cfg = ProviderConfiguration(merchant_id=row.id, application_id=app.id if app else None,
        provider="mpesa", environment=environment, enabled=enabled, mode=mode,
        service_provider_code=code, api_key_ciphertext="fake-key-" + row.slug,
        public_key="fake-pub-" + row.slug, origin="https://" + row.slug + ".example.test")
    db.add(cfg)
    db.flush()
    return cfg


def own(db, row, code):
    db.add(TenantProviderAccount(merchant_id=row.id, provider="mpesa", environment="sandbox",
        shortcode=code, ownership_status="verified", enabled=True))
    db.flush()


def test_company_credentials_never_inherited_from_master(monkeypatch):
    with SessionLocal() as db:
        master, master_app = merchant(db, "master")
        a, aa = merchant(db, "a")
        b, ba = merchant(db, "b")
        db.add(PlatformMerchantSettings(merchant_id=master.id, active=True))
        ac = profile(db, a, aa, "111111")
        bc = profile(db, b, None, "222222")
        own(db, a, "111111")
        own(db, b, "222222")
        db.flush()
        gateway = SimpleNamespace(environment="sandbox", mode="live", service_provider_code="999999")
        monkeypatch.setattr(registry, "active_gateway_provider_configuration", lambda *_: gateway)
        monkeypatch.setitem(registry.PROVIDER_BUILDERS["mpesa"], "gateway", lambda cfg: cfg)
        monkeypatch.setitem(registry.PROVIDER_BUILDERS["mpesa"], "application", lambda cfg, **_: cfg)
        assert registry.get_provider("mpesa", db=db, application_id=aa.id) is ac
        assert registry.get_provider("mpesa", db=db, application_id=ba.id) is bc
        assert registry.get_provider("mpesa", db=db, application_id=master_app.id) is gateway
        for other in ("222222", "999999"):
            with pytest.raises(HTTPException, match="shortcode"):
                registry.get_provider("mpesa", db=db, application_id=aa.id, expected_shortcode=other)
        resource = SimpleNamespace(merchant_id=b.id, application_id=aa.id,
                                   provider="mpesa", metadata_json={"business_shortcode": "111111"})
        with pytest.raises(HTTPException, match="merchant mismatch"):
            provider_for_resource(db, resource)
        with pytest.raises(HTTPException, match="shortcode"):
            registry.get_provider("mpesa", db=db, application_id=master_app.id, expected_shortcode="111111")


def test_no_scope_fallback_when_profile_disabled_or_missing(monkeypatch):
    with SessionLocal() as db:
        row, app = merchant(db, "tenant")
        monkeypatch.setattr(registry, "active_gateway_provider_configuration",
                            lambda *_: pytest.fail("Company must not access master gateway"))
        with pytest.raises(HTTPException, match="Independent"):
            registry.get_provider("mpesa", db=db, application_id=app.id, expected_shortcode="222222")
        profile(db, row, None, "222222")
        profile(db, row, app, "111111", enabled=False)
        with pytest.raises(HTTPException, match="disabled"):
            registry.get_provider("mpesa", db=db, application_id=app.id)


def test_company_live_production_not_authorized(monkeypatch):
    with SessionLocal() as db:
        row, app = merchant(db, "live-tenant", environment="live")
        profile(db, row, app, "111111", environment="production")
        monkeypatch.setitem(registry.PROVIDER_BUILDERS["mpesa"], "application",
                            lambda *_a, **_k: pytest.fail("Live company execution must remain blocked"))
        with pytest.raises(HTTPException, match="not yet authorized"):
            registry.get_provider("mpesa", db=db, application_id=app.id)


def test_company_sandbox_requires_verified_ownership():
    with SessionLocal() as db:
        row, app = merchant(db, "unverified")
        profile(db, row, app, "111111")
        with pytest.raises(HTTPException, match="Verified merchant"):
            registry.get_provider("mpesa", db=db, application_id=app.id)


def test_company_wrong_environment_cannot_fall_back():
    with SessionLocal() as db:
        row, app = merchant(db, "wrong-environment")
        profile(db, row, None, "111111")
        profile(db, row, app, "222222", environment="production")
        with pytest.raises(HTTPException, match="environment"):
            registry.get_provider("mpesa", db=db, application_id=app.id)
