"""Separate, non-executable M-PESA company configuration drafts."""
from sqlalchemy import select

from database.models import Application, Merchant, PlatformMerchantSettings, ProviderConfiguration, TenantMerchantContract, TenantProviderAccount
from database.session import SessionLocal
from services.crypto_service import decrypt_local_secret


ROOT = "/api/v1/admin/merchant-network/tenants"


def setup_companies():
    with SessionLocal() as db:
        master = Merchant(name="Master", slug="master")
        a = Merchant(name="Company A", slug="company-a")
        b = Merchant(name="Company B", slug="company-b")
        db.add_all([master, a, b])
        db.flush()
        db.add(PlatformMerchantSettings(merchant_id=master.id, active=True))
        db.add_all([TenantMerchantContract(master_merchant_id=master.id, tenant_merchant_id=m.id,
                                            custody_mode="own_shortcode") for m in (a, b)])
        aa = Application(merchant_id=a.id, name="A sandbox", environment="test")
        al = Application(merchant_id=a.id, name="A production", environment="live")
        ba = Application(merchant_id=b.id, name="B sandbox", environment="test")
        ma = Application(merchant_id=master.id, name="Master sandbox", environment="test")
        db.add_all([aa, al, ba, ma])
        db.flush()
        ids = (master.id, a.id, b.id, aa.id, al.id, ba.id, ma.id)
        db.commit()
        return ids


def path(m, app):
    return f"{ROOT}/{m}/mpesa-profiles/{app}"


def payload(code="111111", **extra):
    return {"shortcode": code, "origin": "https://company.example", "api_key": "company-a-secret",
            "public_key": "company-a-public", "requested_capabilities": ["collection", "transfer"], **extra}


def test_credentials_separate_and_never_returned(client, admin_token):
    master, a, b, aa, al, ba, ma = setup_companies()
    auth = {"Authorization": f"Bearer {admin_token}"}
    assert client.get(path(a, aa), headers=auth).json()["status"] == "not_configured"
    first = client.put(path(a, aa), headers=auth, json=payload())
    assert first.status_code == 200, first.text
    assert first.json()["live_execution_authorized"] is False
    assert first.json()["status"] == "draft"
    assert first.json()["has_api_key"] and first.json()["has_public_key"]
    assert "company-a-secret" not in first.text and "company-a-public" not in first.text
    second = client.put(path(b, ba), headers=auth, json=payload("222222", api_key="company-b-secret", public_key="company-b-public"))
    assert second.status_code == 200, second.text
    live = client.put(path(a, al), headers=auth, json=payload("333333", api_key="a-live-secret"))
    assert live.status_code == 200, live.text
    assert live.json()["environment"] == "production"
    assert client.get(path(a, ba), headers=auth).status_code == 404
    assert client.put(path(master, ma), headers=auth, json=payload()).status_code == 404
    assert client.put(path(a, aa), headers=auth, json={"shortcode": "111111", "origin": "https://company.example",
                       "requested_capabilities": ["direct_debit"]}).status_code == 200
    response = client.get(path(a, aa), headers=auth)
    assert response.json()["requested_capabilities"] == ["direct_debit"]
    assert "company-a-secret" not in response.text and "company-a-public" not in response.text
    with SessionLocal() as db:
        rows = {r.application_id: r for r in db.scalars(select(ProviderConfiguration)).all()}
        assert set(rows) == {aa, al, ba}
        assert all(not r.enabled and r.mode == "disabled" for r in rows.values())
        assert all(not any(r.metadata_json["capabilities"].values()) for r in rows.values())
        assert decrypt_local_secret(rows[aa].api_key_ciphertext) == "company-a-secret"
        assert decrypt_local_secret(rows[ba].api_key_ciphertext) == "company-b-secret"
        assert decrypt_local_secret(rows[al].api_key_ciphertext) == "a-live-secret"
        assert rows[aa].api_key_ciphertext != "company-a-secret"


def test_invalid_and_unsafe_updates_rejected(client, admin_token):
    master, a, b, aa, al, ba, ma = setup_companies()
    auth = {"Authorization": f"Bearer {admin_token}"}
    with SessionLocal() as db:
        db.add(TenantProviderAccount(merchant_id=b, provider="mpesa", environment="sandbox",
                                     shortcode="222222", ownership_status="verified", enabled=False))
        db.add(ProviderConfiguration(merchant_id=b, application_id=ba, provider="mpesa", environment="sandbox",
                                     mode="simulator", enabled=True, service_provider_code="222222"))
        db.commit()
    assert client.put(path(a, aa), headers=auth, json=payload("222222")).status_code == 409
    assert client.put(path(b, ba), headers=auth, json=payload()).status_code == 409
    assert client.put(path(a, al), headers=auth, json=payload(origin="*")).status_code == 422
    assert client.put(path(a, aa), headers=auth, json=payload(enabled=True)).status_code == 422
    assert client.put(path(a, aa), headers=auth, json=payload(requested_capabilities=["unknown"])).status_code == 422
    assert client.put(path(a, aa), headers=auth, json=payload()).status_code == 200
    assert client.put(path(a, aa), headers=auth, json={"shortcode": "333333", "origin": "https://company.example"}).status_code == 409
    legacy = client.post("/api/v1/admin/provider-configurations", headers=auth,
                         json={"merchant_id": a, "application_id": aa, "provider": "mpesa", "enabled": True, "mode": "live"})
    assert legacy.status_code == 409
    client.cookies.clear()
    assert client.get(path(a, aa)).status_code == 401
    assert client.put(path(a, aa), json=payload()).status_code == 401
