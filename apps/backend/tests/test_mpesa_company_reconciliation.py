"""Company reconciliation is read-only and never treats local evidence as provider attestation."""
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select

from database.models import (
    Application, JournalEntry, Merchant, PaymentIntent, PlatformMerchantSettings,
    ProviderTransaction, ReconciliationItem, TenantMerchantContract, TenantProviderAccount,
)
from database.session import SessionLocal

WHEN = datetime(2026, 6, 5, 12, tzinfo=timezone.utc)


def setup():
    with SessionLocal() as db:
        master = Merchant(name="Master", slug="monitor-master")
        own = Merchant(name="Company", slug="monitor-company")
        foreign = Merchant(name="Other", slug="monitor-other")
        db.add_all([master, own, foreign]); db.flush()
        db.add(PlatformMerchantSettings(merchant_id=master.id, active=True))
        db.add(TenantMerchantContract(master_merchant_id=master.id, tenant_merchant_id=own.id,
            custody_mode="own_shortcode", status="approved", kyc_status="verified"))
        apps = [Application(merchant_id=own.id, name="Sandbox", environment="test"),
                Application(merchant_id=own.id, name="Live", environment="live"),
                Application(merchant_id=foreign.id, name="Foreign", environment="test")]
        db.add_all(apps); db.flush()
        for merchant, environment, shortcode in ((own,"sandbox","123456"), (own,"production","654321"),
                                                 (foreign,"sandbox","999999")):
            db.add(TenantProviderAccount(merchant_id=merchant.id, provider="mpesa", environment=environment,
                shortcode=shortcode, ownership_status="verified", enabled=True))
        ids = (own.id, foreign.id, *(a.id for a in apps))
        db.commit()
        return ids


def collection(db, merchant, app, ref, status="succeeded"):
    p = PaymentIntent(public_id="payment-"+ref, merchant_id=merchant, application_id=app,
        amount=Decimal("50"), currency="LSL", reference=ref, provider="mpesa",
        status=status, customer_phone="SECRET-PHONE")
    db.add(p); db.flush()
    t = ProviderTransaction(merchant_id=merchant, application_id=app, resource_type="payment_intent",
        resource_id=p.id, provider="mpesa", direction="inbound", amount=p.amount, currency="LSL",
        status=status, transaction_reference=ref, third_party_conversation_id="conv-"+ref,
        provider_transaction_id="provider-"+ref, created_at=WHEN,
        confirmed_at=WHEN if status=="succeeded" else None,
        raw_request={"api_key":"SECRET-KEY"}, raw_response={"private":"SECRET-RESPONSE"})
    db.add(t); db.flush()
    return t


def item(db, merchant, tx, amount="50.00", provider_ref=None):
    db.add(ReconciliationItem(merchant_id=merchant, provider="mpesa", gateway_transaction_id=tx.id,
        provider_transaction_id=provider_ref or tx.provider_transaction_id, reconciliation_date=WHEN.date(),
        status="matched", expected_amount=tx.amount, provider_amount=Decimal(amount), currency="LSL"))


def test_company_monitor_scope_discrepancies_and_no_financial_mutations(client, admin_token):
    own, foreign, app, live, other = setup()
    with SessionLocal() as db:
        good = collection(db, own, app, "good")
        unresolved = collection(db, own, app, "unknown", "unknown")
        wrong = collection(db, own, app, "mismatch")
        absent = collection(db, own, app, "missing")
        failed = collection(db, own, app, "failed", "failed")
        item(db, own, good); item(db, own, wrong, "49.99")
        item(db, foreign, absent, provider_ref="PRIVATE-FOREIGN")
        item(db, own, unresolved)
        collection(db, own, live, "live")
        collection(db, foreign, other, "foreign")
        ids = good.id, unresolved.id, wrong.id, absent.id, failed.id
        db.commit()
    headers={"Authorization":f"Bearer {admin_token}"}
    url=f"/api/v1/admin/merchant-network/tenants/{own}/mpesa-profiles/{app}/reconciliation-monitor"
    params={"start_date":"2026-06-05","end_date":"2026-06-05"}
    response=client.get(url, headers=headers, params=params)
    assert response.status_code==200, response.text
    report=response.json()
    assert report["transaction_count"]==5 and report["locally_matched_count"]==1
    assert report["manual_review_count"]==4
    assert report["local_matched_gross"]["payment_intent"]=="50.00"
    assert report["wallet_accounts"]==[{"shortcode":"123456","ownership_status":"verified",
        "enabled":True,"provider_balance":None,"balance_verified":False}]
    assert report["commission"]["outstanding_payable_minor"] is None
    findings={r["transaction_id"]:r for r in report["rows"]}
    assert findings[ids[0]]["local_statement_matched"]
    assert findings[ids[1]]["recommended_action"]=="investigate_original_reference_never_resend"
    assert "statement_identity_amount_or_status_mismatch" in findings[ids[2]]["findings"]
    assert "no_linked_statement" in findings[ids[3]]["findings"]
    assert findings[ids[4]]["recommended_action"]=="review_failure_no_automatic_retry"
    assert not report["provider_attestation_verified"] and not report["wallet_balance_verified"]
    assert not report["automatic_retry_authorized"] and not report["live_execution_authorized"]
    assert "SECRET-" not in response.text and "PRIVATE-FOREIGN" not in response.text
    assert client.get(url.replace(app,other),headers=headers,params=params).status_code==404
    assert client.get(url,headers=headers,params={**params,"end_date":"2026-09-01"}).status_code==409
    with SessionLocal() as db:
        assert db.get(ProviderTransaction, ids[1]).status=="unknown"
        assert db.scalar(select(func.count()).select_from(JournalEntry))==0
        assert db.scalar(select(func.count()).select_from(ReconciliationItem))==4


def test_duplicate_identity_and_conflicting_statement_not_matched(client, admin_token):
    own, _, app, _, _=setup()
    with SessionLocal() as db:
        one=collection(db,own,app,"one")
        two=collection(db,own,app,"two")
        two.provider_transaction_id=one.provider_transaction_id
        item(db,own,one); item(db,own,two); item(db,own,two)
        db.commit()
    url=f"/api/v1/admin/merchant-network/tenants/{own}/mpesa-profiles/{app}/reconciliation-monitor"
    result=client.get(url,headers={"Authorization":f"Bearer {admin_token}"},
        params={"start_date":"2026-06-05","end_date":"2026-06-05"})
    assert result.status_code==200,result.text
    report=result.json()
    assert report["locally_matched_count"]==0 and report["manual_review_count"]==2
    assert all("duplicate_local_transaction_identity" in r["findings"] for r in report["rows"])
    assert any("ambiguous_linked_statements" in r["findings"] for r in report["rows"])
