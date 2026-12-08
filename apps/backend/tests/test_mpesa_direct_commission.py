"""Direct commission estimates and historical local-journal reconciliation."""
from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import func, select

from database.models import (
    Application, JournalEntry, Merchant, MerchantCommercialAgreement,
    MpesaDirectB2BRequest, PaymentIntent, PlatformMerchantSettings,
    ProviderTransaction, Reversal, TenantMerchantContract,
)
from database.session import SessionLocal
from services.ledger import post_journal

CONFIRMED = datetime(2026, 6, 5, 12, tzinfo=timezone.utc)


def setup():
    with SessionLocal() as db:
        master = Merchant(name="Master", slug="commission-master")
        company = Merchant(name="Company", slug="commission-company")
        db.add_all([master, company]); db.flush()
        db.add(PlatformMerchantSettings(merchant_id=master.id, active=True))
        db.add(TenantMerchantContract(master_merchant_id=master.id, tenant_merchant_id=company.id,
            custody_mode="own_shortcode", status="approved", kyc_status="verified", effective_at=datetime(2020, 1, 1, tzinfo=timezone.utc)))
        db.add(MerchantCommercialAgreement(merchant_id=company.id, version=1, status="approved",
            currency="LSL", effective_at=datetime(2020, 1, 1, tzinfo=timezone.utc), inbound_percentage_fee=Decimal("1"),
            outbound_percentage_fee=Decimal("2"), outbound_fixed_fee=Decimal("0.50")))
        app = Application(merchant_id=company.id, name="Sandbox", environment="test")
        other = Application(merchant_id=company.id, name="Production", environment="live")
        db.add_all([app, other]); db.flush()
        ids = company.id, app.id, other.id
        db.commit()
        return ids


def add_collection(db, company, app, ref, *, direct=True, fee=True, reversal=False):
    payment = PaymentIntent(public_id=f"pay-{ref}", merchant_id=company, application_id=app,
        amount=Decimal("100"), currency="LSL", provider="mpesa", reference=ref,
        status="partially_reversed" if reversal else "succeeded",
        metadata_json={"settlement_mode":"provider_direct" if direct else "gateway", "business_shortcode":"123456"})
    db.add(payment); db.flush()
    tx = ProviderTransaction(merchant_id=company, application_id=app, provider="mpesa",
        resource_type="payment_intent", resource_id=payment.id, direction="inbound",
        amount=payment.amount, currency="LSL", status="succeeded", confirmed_at=CONFIRMED,
        transaction_reference=ref, third_party_conversation_id=f"conv-{ref}", provider_transaction_id=f"provider-{ref}")
    db.add(tx); db.flush()
    if fee:
        post_journal(db, merchant_id=company, application_id=app, source_type="provider_transaction",
            source_id=tx.id, reference=f"provider:{tx.id}", description="Historical fee", currency="LSL",
            lines=[("gateway_fee_receivable", Decimal("3"), Decimal("0"), None),
                   ("gateway_fee_revenue", Decimal("0"), Decimal("3"), None)])
    if reversal:
        rev = Reversal(public_id=f"rev-{ref}", merchant_id=company, application_id=app,
            provider_transaction_id=tx.id, amount=Decimal("50"), reason="test", status="succeeded",
            provider_reversal_transaction_id=f"provider-rev-{ref}")
        db.add(rev); db.flush()
        post_journal(db, merchant_id=company, application_id=app, source_type="reversal",
            source_id=rev.id, reference=f"reversal:{rev.id}", description="Historical reversal fee", currency="LSL",
            lines=[("gateway_fee_revenue", Decimal("1.50"), Decimal("0"), None),
                   ("gateway_fee_receivable", Decimal("0"), Decimal("1.50"), None)])
    return tx.id


def path(company, app):
    return f"/api/v1/admin/merchant-network/tenants/{company}/mpesa-profiles/{app}/commission-"


def test_estimate_approved_agreement_only(client, admin_token):
    company, app, _ = setup()
    headers = {"Authorization": f"Bearer {admin_token}"}
    url = path(company, app) + "quote"
    for direction, expected in (("incoming", 101), ("outgoing", 251)):
        response = client.post(url, headers=headers, json={"direction":direction,"amount_minor":10050})
        assert response.status_code == 200, response.text
        assert response.json()["commission_minor"] == expected
        assert response.json()["provider_cost_minor"] is None
        assert response.json()["estimate_only"] and not response.json()["live_execution_authorized"]
    assert client.post(url, headers=headers, json={"direction":"incoming","amount_minor":True}).status_code == 422
    with SessionLocal() as db:
        agreement = db.scalar(select(MerchantCommercialAgreement))
        agreement.status = "retired"; db.commit()
    assert client.post(url, headers=headers, json={"direction":"incoming","amount_minor":100}).status_code == 409


def test_historical_ledger_and_environment_isolation(client, admin_token):
    company, app, other = setup()
    with SessionLocal() as db:
        add_collection(db, company, app, "first", reversal=True)
        add_collection(db, company, app, "excluded", direct=False)
        add_collection(db, company, other, "live")
        db.commit()
    headers = {"Authorization": f"Bearer {admin_token}"}
    url = path(company, app) + "reconciliation?start_date=2026-06-05&end_date=2026-06-05"
    response = client.get(url, headers=headers)
    assert response.status_code == 200, response.text
    report = response.json()
    assert len(report["rows"]) == 1 and report["review_count"] == 0
    # Existing accrual of M3, not the agreement's current M1 estimate.
    assert report["matched_fee_minor"] == 300 and report["matched_refund_minor"] == 150
    assert report["matched_net_recorded_minor"] == 150
    assert report["instruction_draft"]["amount_minor"] == 150
    assert not report["payable_verified"] and not report["provider_payment_verified"]
    assert not report["money_moved"] and not report["live_execution_authorized"]
    with SessionLocal() as db:
        add_collection(db, company, app, "missing", fee=False)
        db.commit()
    report = client.get(url, headers=headers).json()
    assert len(report["rows"]) == 2 and report["review_count"] == 1
    assert report["instruction_draft"] is None
    assert report["matched_net_recorded_minor"] == 150
    assert any("missing_or_invalid_fee_journal" in r["issues"] for r in report["rows"])
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(JournalEntry)) == 4
        assert db.scalar(select(func.count()).select_from(MpesaDirectB2BRequest)) == 0
    assert client.get(path(company, app) + "reconciliation?start_date=2026-01-01&end_date=2026-06-05", headers=headers).status_code == 409
