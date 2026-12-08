"""Direct master/company B2B preview: identity resolution, no financial effects."""
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from database.models import (
    Application, GatewayProviderConfiguration, JournalEntry, Merchant,
    MerchantCommercialAgreement, PlatformMerchantSettings, ProviderConfiguration,
    ProviderTransaction, TenantMerchantContract, TenantProviderAccount, Transfer,
)
from database.session import SessionLocal
from services.mpesa_direct_b2b_preview import preview_direct_b2b
from services.mpesa_pass_through_lifecycle import TransactionError


def setup(db, *, enabled=True):
    master = Merchant(name="Ithute", slug="b2b-master")
    company = Merchant(name="Lender", slug="b2b-company")
    other = Merchant(name="Other", slug="b2b-other")
    db.add_all([master, company, other])
    db.flush()
    db.add(PlatformMerchantSettings(merchant_id=master.id, active=True))
    contract = TenantMerchantContract(master_merchant_id=master.id, tenant_merchant_id=company.id,
                    custody_mode="own_shortcode", status="approved", kyc_status="verified")
    agreement = MerchantCommercialAgreement(merchant_id=company.id, version=1, status="approved",
                        currency="LSL", inbound_percentage_fee=Decimal("1"), outbound_percentage_fee=Decimal("2"))
    app = Application(merchant_id=company.id, name="Company sandbox", environment="test")
    live = Application(merchant_id=company.id, name="Company production", environment="live")
    foreign = Application(merchant_id=other.id, name="Foreign app", environment="test")
    db.add_all([contract, agreement, app, live, foreign])
    db.flush()
    profile = ProviderConfiguration(merchant_id=company.id, application_id=app.id, provider="mpesa",
        environment="sandbox", mode="live" if enabled else "disabled", enabled=enabled,
        service_provider_code="111111", origin="https://company.example",
        api_key_ciphertext="synthetic-company-secret", public_key="synthetic-company-key",
        metadata_json={"capabilities":{"transfer": enabled}, "requested_capabilities":["transfer"]})
    gateway = GatewayProviderConfiguration(provider="mpesa", environment="sandbox", mode="live",
        enabled=True, active=True, service_provider_code="999999", origin="https://master.example",
        api_key_ciphertext="synthetic-master-secret", public_key="synthetic-master-key",
        metadata_json={"capabilities":{"transfer": True}})
    accounts = [
        TenantProviderAccount(merchant_id=company.id, provider="mpesa", environment="sandbox",
            shortcode="111111", ownership_status="verified", enabled=enabled),
        TenantProviderAccount(merchant_id=master.id, provider="mpesa", environment="sandbox",
            shortcode="999999", ownership_status="verified", enabled=True),
    ]
    db.add_all([profile, gateway, *accounts])
    db.flush()
    return master, company, app, live, foreign, profile, gateway, contract, accounts


def preview(db, company, app, direction="company_to_master", purpose="commission_payment"):
    return preview_direct_b2b(db, company_id=company.id, application_id=app.id,
                              direction=direction, purpose=purpose, amount_minor=1500)


def test_direct_identity_and_sender_credentials_without_provider_or_posting(monkeypatch):
    from integrations import registry
    def no_provider(*args, **kwargs):
        pytest.fail("Preview must not construct a provider")
    monkeypatch.setattr(registry, "get_provider", no_provider)
    monkeypatch.setitem(registry.PROVIDER_BUILDERS["mpesa"], "gateway", no_provider)
    monkeypatch.setitem(registry.PROVIDER_BUILDERS["mpesa"], "application", no_provider)
    with SessionLocal() as db:
        master, company, app, *_ = setup(db)
        forward = preview(db, company, app)
        assert forward["sender"]["merchant_id"] == company.id
        assert forward["sender"]["shortcode"] == "111111"
        assert forward["recipient"]["merchant_id"] == master.id
        assert forward["recipient"]["shortcode"] == "999999"
        assert forward["sender_credential_scope"] == "company_application"
        assert forward["configuration_checks_passed"]
        assert forward["agreement_version"] == 1
        assert forward["proposed_amount_minor"] == forward["planned_recipient_amount_minor"] == 1500
        backward = preview(db, company, app, "master_to_company", "funding_transfer")
        assert backward["sender"]["shortcode"] == "999999"
        assert backward["recipient"]["shortcode"] == "111111"
        assert backward["sender_credential_scope"] == "master_gateway"
        assert backward["configuration_checks_passed"]
        for value in (forward, backward):
            assert not value["live_execution_authorized"]
            assert not value["money_moved"]
            assert not value["fee_payable_verified"]
            assert not value["provider_cost_verified"]
            assert "synthetic-" not in repr(value)
        for model in (ProviderTransaction, Transfer, JournalEntry):
            assert db.scalar(select(func.count()).select_from(model)) == 0
        with pytest.raises(TransactionError, match="Commission"):
            preview(db, company, app, "master_to_company", "commission_payment")


def test_draft_and_environment_isolation():
    with SessionLocal() as db:
        master, company, app, live, foreign, profile, gateway, contract, accounts = setup(db, enabled=False)
        result = preview(db, company, app)
        assert not result["configuration_checks_passed"]
        assert "company_profile_not_active" in result["configuration_blockers"]
        assert "sender_b2b_product_not_approved" in result["configuration_blockers"]
        assert "verified_account_or_commercial_approval_required" in result["configuration_blockers"]
        prod = preview(db, company, live)
        assert prod["environment"] == "production"
        assert prod["sender"]["shortcode"] is None
        assert prod["recipient"]["shortcode"] is None
        assert "master_profile_missing" in prod["configuration_blockers"]
        with pytest.raises(TransactionError, match="outside company"):
            preview(db, company, foreign)
        contract.status = "suspended"
        db.flush()
        with pytest.raises(TransactionError, match="enrollment"):
            preview(db, company, app)


def test_same_shortcode_and_mismatched_verified_owner_block():
    with SessionLocal() as db:
        _, company, app, _, _, profile, gateway, *_ = setup(db)
        profile.service_provider_code = gateway.service_provider_code
        db.flush()
        result = preview(db, company, app)
        assert not result["configuration_checks_passed"]
        assert "same_shortcode" in result["configuration_blockers"]
        assert "company_shortcode_ownership_mismatch" in result["configuration_blockers"]


def test_admin_preview_rejects_injected_parties_and_malformed_amount(client, admin_token):
    with SessionLocal() as db:
        _, company, app, _, foreign, *_ = setup(db, enabled=False)
        company_id, app_id, foreign_id = company.id, app.id, foreign.id
        db.commit()
    path = f"/api/v1/admin/merchant-network/tenants/{company_id}/mpesa-profiles/{app_id}/b2b-preview"
    auth = {"Authorization": f"Bearer {admin_token}"}
    body = {"direction": "company_to_master", "purpose": "commission_payment", "amount_minor": 1500}
    response = client.post(path, headers=auth, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["sender"]["shortcode"] == "111111"
    assert response.json()["live_execution_authorized"] is False
    for invalid in ({"sender_shortcode": "666666"}, {"recipient_merchant_id": "other"}, {"amount_minor": 0}, {"amount_minor": 1.5}, {"amount_minor": True}):
        assert client.post(path, headers=auth, json={**body, **invalid}).status_code == 422
    wrong = path.replace(app_id, foreign_id)
    assert client.post(wrong, headers=auth, json=body).status_code == 404
    assert client.post(path, headers=auth, json={**body, "direction": "master_to_company"}).status_code == 409
    client.cookies.clear()
    assert client.post(path, json=body).status_code in (401, 403)
