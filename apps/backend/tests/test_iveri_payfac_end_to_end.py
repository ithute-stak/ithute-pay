"""One offline multi-company journey across the real PayFac HTTP routes.

Only the database and local test card fixtures are provisioned directly.
No live credentials, provider calls, real funds or LoanHub code are involved.
"""
import json
import os
import socket
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from core.security import create_access_token
from database.base import Base
from database.config.config import settings
from database.models import (
    ApiKey, Application, CardInstallment, CollectionDraft, Event,
    FundingLedgerEntry, IVeriPayfacBeneficiary, IVeriPayfacDisbursement,
    IVeriPayfacInstallmentRoute, IVeriPayfacLoanBinding, IVeriPayfacProfile,
    IVeriPayfacSplitEvidence, IVeriSyntheticInvoice, JournalEntry, JournalLine,
    LedgerEntry, Merchant, PaymentIntent, PaymentToken, Payout,
    PlatformMerchantSettings, TenantMerchantContract, ProviderConfiguration, ProviderOperation,
    ProviderTransaction, Settlement, SettlementInstruction, Transfer, User,
    WebhookDelivery, WebhookEndpoint,
)
from database.models.card_installment import CardInstallmentFeeSnapshot
from database.models.collection import LenderRepaymentSnapshot, LoanRepaymentHold
from database.session import get_db
from providers.iveri.authentication import DigestCredentials
from providers.iveri.cards import CardToken
from providers.iveri.config import IVeriTestConfig
from providers.iveri.credential_binding import seal_credentials
from routers import collections, iveri_admin, iveri_agreements, iveri_payfac, merchant_network_admin
from scripts.payfac_developer_smoke import signed_headers, verify_preview
from services.card_consents import register_consent_fixture
from services.card_installments import plan_installment
from services.payment_customers import register_customer
from services.payment_tokens import register_fixture
from services.security_service import sha256_text

API = "/api/v1"
COLLECTIONS = API + "/payments/collections"
PAYFAC = API + "/payments/payfac"
NETWORK = API + "/admin/merchant-network"
ADMIN = API + "/admin/iveri/payfac/merchants"
READ_SCOPE = "payments:disbursements:test"
SUBMIT_SCOPE = "payments:disbursements:submit:test"
CONFIRM = {"confirm_synthetic_only": True}
FLAGS = (
    "bank_accounts_verified", "provider_certified", "dispatch_enabled",
    "posting_enabled", "execution_authorized", "live_enabled",
)


@pytest.fixture
def isolated_payfac(monkeypatch):
    monkeypatch.setattr(settings, "DATA_ENCRYPTION_KEY", "synthetic-test-encryption-key-only-12345")
    monkeypatch.setattr(settings, "ITHUTE_AUTH_ENABLED", False)
    monkeypatch.setattr(settings, "API_SIGNATURE_REQUIRED_BY_DEFAULT", True)
    # HMAC and body verification are real; Redis replay protection has its
    # own infrastructure tests. No external Redis or HTTP service is used.
    monkeypatch.setattr(settings, "REDIS_URL", "")
    attempts = []

    def deny_network(*args, **kwargs):
        attempts.append("outbound")
        raise AssertionError("PayFac end-to-end rehearsal must not access the network")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", deny_network)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", deny_network)
    monkeypatch.setattr(socket, "create_connection", deny_network)
    monkeypatch.setattr(socket.socket, "connect", deny_network)
    monkeypatch.setattr(socket.socket, "connect_ex", deny_network)
    migrated_url = os.environ.get("PAYFAC_MIGRATED_DATABASE_URL")
    require_postgres = os.environ.get("PAYFAC_REQUIRE_MIGRATED_POSTGRES") == "true"
    if migrated_url or require_postgres:
        if not migrated_url or not require_postgres:
            pytest.fail("Migrated PostgreSQL acceptance requires both explicit settings")
        url = make_url(migrated_url)
        if (
            url.drivername != "postgresql+psycopg"
            or url.host != "127.0.0.1"
            or url.port != 5432
            or url.username != "payfac_ci"
            or url.database != "ithute_payfac_acceptance_test"
            or url.query
            or settings.ENVIRONMENT != "test"
        ):
            pytest.fail("Refusing PayFac acceptance against a non-disposable local PostgreSQL database")
        engine = create_engine(url, connect_args={"connect_timeout": 5})
        # Do not create/drop any PostgreSQL tables here. The workflow runs the
        # actual Alembic history first; an unmigrated or reused DB must fail.
        try:
            with engine.connect() as db:
                assert db.scalar(text("SELECT current_database()")) == url.database
                assert db.scalar(text("SELECT current_user")) == url.username
                versions = db.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
                assert sorted(versions) == sorted(ScriptDirectory.from_config(Config("alembic.ini")).get_heads())
                assert db.scalar(select(func.count()).select_from(Merchant)) == 0, "Acceptance DB must be fresh"
            assert engine.dialect.name == "postgresql"
        except BaseException:
            engine.dispose()
            raise
    else:
        engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
    api = FastAPI()
    for module in (merchant_network_admin, iveri_admin, iveri_agreements, iveri_payfac, collections):
        api.include_router(module.router, prefix=API)

    def session():
        with Session(engine) as db:
            yield db

    api.dependency_overrides[get_db] = session
    try:
        with TestClient(api) as client:
            yield engine, client
        assert attempts == []
    finally:
        engine.dispose()


def expect(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def machine(client, key, method, path, payload=None, *, status=200, idempotency=None):
    body = json.dumps(payload, separators=(",", ":")).encode() if payload is not None else b""
    headers = signed_headers(key, method, path, body)
    if idempotency:
        headers["Idempotency-Key"] = idempotency
    response = client.request(method, path, content=body, headers=headers)
    result = expect(response, status)
    if status < 400:
        assert response.headers.get("cache-control") == "no-store"
    return result


def inert(data):
    assert all(data[flag] is False for flag in FLAGS)


def admin_path(mid, aid):
    return f"{ADMIN}/{mid}/applications/{aid}"


def test_multi_company_payfac_loan_journey(isolated_payfac):
    engine, client = isolated_payfac
    today = datetime.now(ZoneInfo("Africa/Maseru")).date()
    shared_loan = str(uuid4())  # Deliberately the same lender-local reference.
    commission_account = str(uuid4())
    proposer, reviewer = str(uuid4()), str(uuid4())
    with Session(engine) as db:
        master, alpha, beta = [Merchant(name=n, slug="e2e-" + n.lower()) for n in ("Master", "Alpha", "Beta")]
        db.add_all([master, alpha, beta])
        db.flush()
        initial, recurring = [Application(merchant_id=master.id, name=n, environment="test")
                              for n in ("Initial", "Recurring")]
        apps = [Application(merchant_id=m.id, name="Test", environment="test") for m in (alpha, beta)]
        db.add_all([initial, recurring, *apps])
        db.add_all([
            User(id=proposer, email="e2e-proposer@example.invalid", password_hash="unused", role="platform_admin"),
            User(id=reviewer, email="e2e-reviewer@example.invalid", password_hash="unused", role="platform_admin"),
        ])
        db.flush()
        master_id, initial_id, recurring_id = master.id, initial.id, recurring.id
        companies = []
        for i, (merchant, app) in enumerate(zip((alpha, beta), apps), start=1):
            companies.append({
                "mid": merchant.id, "aid": app.id, "sub": "TEST-" + merchant.name.upper(),
                "funding": str(uuid4()), "settlement": str(uuid4()),
                "borrower": str(uuid4()), "account": str(uuid4()),
                "principal": i * 100000, "gross": i * 25000, "rate": i,
                "collection_key": "ipb_test_" + uuid4().hex + uuid4().hex,
            })
        db.commit()

    proposed_by = {"Authorization": "Bearer " + create_access_token(proposer)}
    reviewed_by = {"Authorization": "Bearer " + create_access_token(reviewer)}

    # Real platform setup and independent merchant-network review.
    master = expect(client.post(NETWORK + "/master", headers=proposed_by,
                               json={"merchant_id": master_id}), 201)
    assert master["active"] and not master["shared_custody_enabled"]
    for app_id, product in ((initial_id, "collections"), (recurring_id, "recurring")):
        url = f"{API}/admin/iveri/merchants/{master_id}/applications/{app_id}/environment-profiles/sandbox"
        expect(client.put(url, headers=proposed_by, json={
            "expected_version": 0, "certificate_id": str(uuid4()),
            "provider_application_id": str(uuid4()), "authentication": "legacy",
            "currency": "LSL", "products": [product],
        }))

    destination = admin_path(master_id, initial_id) + "/commission-destination"
    expect(client.post(destination, headers=proposed_by,
                       json={**CONFIRM, "account_reference": commission_account}), 201)
    expect(client.post(destination + "/review", headers=proposed_by), 409)
    assert expect(client.post(destination + "/review", headers=reviewed_by))["state"] == "reviewed"

    loan_url = PAYFAC + "/disbursements/" + shared_loan
    events_url = PAYFAC + "/events"
    for company in companies:
        mid, aid = company["mid"], company["aid"]
        base = admin_path(mid, aid)
        readiness_path = base + "/certification-readiness"
        expect(client.get(readiness_path), 401)
        empty = expect(client.get(readiness_path, headers=reviewed_by))
        assert empty["release_decision"] == "no_go" and empty["checks"]["company_profile"] == "not_recorded"
        assert all(value == 0 for value in empty["historical_evidence"].values())
        inert(empty)
        tenant = expect(client.post(NETWORK + "/tenants", headers=proposed_by,
                                    json={"merchant_id": mid}), 201)
        assert tenant["status"] == "pending"
        terms = {"approve": True, "kyc_verified": True, "evidence_reference": "synthetic-e2e-kyc"}
        expect(client.post(NETWORK + "/tenants/" + mid + "/review", headers=proposed_by, json=terms), 409)
        assert expect(client.post(NETWORK + "/tenants/" + mid + "/review",
                                  headers=reviewed_by, json=terms))["status"] == "approved"

        profile = expect(client.post(base, headers=proposed_by, json={
            "master_application_id": initial_id, "sub_id": company["sub"],
            "name": "Synthetic lender", "city": "Maseru", "region": "Maseru", "postal_code": "100",
            "address": "Synthetic Street", "category_code": "5311",
            "settlement_reference": company["settlement"], "funding_reference": company["funding"],
        }), 201)
        assert profile["state"] == "pending"
        pending_cert = expect(client.get(readiness_path, headers=reviewed_by))
        assert pending_cert["checks"]["company_profile"] == "pending_review"
        assert pending_cert["checks"]["recurring_mapping"] == "not_recorded"
        assert pending_cert["release_decision"] == "no_go"
        expect(client.post(base + "/review", headers=proposed_by), 409)
        assert expect(client.post(base + "/review", headers=reviewed_by))["state"] == "reviewed"
        mapping = base + "/recurring-mapping"
        expect(client.post(mapping, headers=proposed_by, json={
            "recurring_application_id": recurring_id, "expected_recurring_profile_version": 1,
        }), 201)
        expect(client.post(mapping + "/review", headers=proposed_by), 409)
        expect(client.post(mapping + "/review", headers=reviewed_by))

        agreement_path = API + "/admin/iveri/agreements/" + mid
        agreement = expect(client.post(agreement_path, headers=proposed_by,
                                       json={"recurring_rate": str(company["rate"])}), 201)
        expect(client.post(agreement_path + "/" + agreement["id"] + "/approve", headers=reviewed_by))
        company["agreement"] = agreement["id"]

        # New PayFac developer credentials are issued by the production router,
        # in test mode only; they cannot be used to collect or review.
        for name, scope in (("read", READ_SCOPE), ("submit", SUBMIT_SCOPE)):
            credential = expect(client.post(base + "/developer-credentials", headers=reviewed_by,
                                            json={"name": "E2E " + name, "scope": scope}), 201)
            assert credential["environment"] == "test" and credential["live_enabled"] is False
            company[name] = credential["secret"]
            company[name + "_id"] = credential["credential"]["id"]

        # Provision the existing collection rehearsal credential, synthetic
        # card token and consent via established local fixture services. This
        # does NOT simulate bank enrollment or verified master-bound tokens.
        with Session(engine) as db:
            scope = {"merchant_id": mid, "application_id": aid}
            key = company["collection_key"]
            db.add(ApiKey(application_id=aid, name="E2E collection", prefix=key[:16],
                          last4=key[-4:], secret_hash=sha256_text(key), scopes=["payments:collections:test"]))
            customer = register_customer(db, **scope, key="borrower-e2e", external_reference=company["borrower"])
            credentials = DigestCredentials(IVeriTestConfig(str(uuid4()), str(uuid4())), "synthetic-e2e")
            db.add(ProviderConfiguration(**scope, provider="iveri", environment="sandbox", mode="disabled",
                                         enabled=False, api_key_ciphertext=seal_credentials(credentials, **scope)))
            db.flush()
            token = register_fixture(db, **scope, customer_id=customer.id,
                                     token=CardToken(str(uuid4()), "1234........5678", "1229"))
            consent = register_consent_fixture(db, **scope, customer_id=customer.id, public_token=token.public_token,
                                               reference="e2e-consent", evidence_sha256="a" * 64,
                                               maximum_minor=company["gross"], starts_on=today, ends_on=today,
                                               frequency="once")
            item = plan_installment(db, **scope, customer_id=customer.id, consent_id=consent.id,
                                    due_on=today, amount_minor=company["gross"])
            company.update(customer=customer.id, token=token.public_token, installment=item.id,
                           token_id=token.id, token_ciphertext=token.ciphertext)
            db.add(WebhookEndpoint(application_id=aid, merchant_id=mid, url="https://example.invalid/e2e",
                                   signing_secret_hash="unused", secret_ciphertext="unused", enabled=True,
                                   event_types=[]))
            db.commit()

    # Origination to repayment: same loan UUID, different companies and amounts.
    for company in companies:
        base = admin_path(company["mid"], company["aid"])
        read, submit, collect = company["read"], company["submit"], company["collection_key"]
        context_path = PAYFAC + "/context"
        expect(client.get(context_path), 401)
        for key, scope in ((read, READ_SCOPE), (submit, SUBMIT_SCOPE)):
            identity = machine(client, key, "GET", context_path)
            inert(identity)
            assert identity == {
                "merchant_id": company["mid"], "application_id": company["aid"],
                "scope": scope, "environment": "test", "source": "sandbox_rehearsal",
                **{flag: False for flag in FLAGS},
            }
        machine(client, collect, "GET", context_path, status=403)
        machine(client, submit, "GET", events_url, status=403)
        borrower = PAYFAC + "/beneficiaries/" + company["borrower"]
        ben_request = {**CONFIRM, "account_reference": company["account"]}
        instruction = {**CONFIRM, "borrower_reference": company["borrower"],
                       "principal_minor": company["principal"], "commission_bps": 200, "provider_cost_minor": 35}
        machine(client, read, "POST", loan_url, instruction, status=403)
        machine(client, submit, "GET", loan_url, status=403)
        machine(client, submit, "POST", borrower, ben_request, status=201)
        pending = machine(client, submit, "POST", loan_url, instruction, status=201)
        assert machine(client, submit, "POST", loan_url, instruction) == pending
        assert machine(client, read, "GET", loan_url) == pending
        assert pending["application_id"] == company["aid"]
        assert pending["borrower_credit_minor"] == company["principal"]
        assert pending["commission_minor"] == company["principal"] * 2 // 100
        assert pending["lender_debit_minor"] == company["principal"] + pending["commission_minor"] + 35
        inert(pending)
        assert machine(client, read, "GET", loan_url + "/readiness")["rehearsal_ready"] is False
        expect(client.post(base + "/disbursements/" + shared_loan + "/review", headers=reviewed_by))
        expect(client.post(base + "/beneficiaries/" + company["borrower"] + "/review", headers=reviewed_by))
        ready = machine(client, read, "GET", loan_url + "/readiness")
        assert ready["rehearsal_ready"] and ready["readiness_reason"] == "synthetic_match"
        assert not ready["bank_disbursement_approved"] and not ready["beneficiary_verified"]
        inert(ready)
        admin_loan = expect(client.get(base + "/disbursements/" + shared_loan, headers=reviewed_by))
        assert admin_loan["funding_reference"] == company["funding"]

        # The collection path resolves company identity from its own HMAC key.
        route = machine(client, collect, "GET", COLLECTIONS + "/payfac-recurring-route-preview")
        assert route["merchant_sub_id"] == company["sub"]
        assert route["application_id"] == company["aid"] and route["settlement_model"] == "provider_direct"
        inert(route)
        claim = {**CONFIRM, "customer_id": company["customer"], "loan_reference": shared_loan,
                 "installment_reference": company["installment"], "version": 1,
                 "as_of": today.isoformat(), "due_on": today.isoformat(), "currency": "LSL",
                 "outstanding_minor": company["principal"], "installment_remaining_minor": company["gross"]}
        snapshot = machine(client, collect, "POST", COLLECTIONS + "/lender-snapshots", claim)
        assert snapshot["outstanding_minor"] == company["principal"] and not snapshot["debt_verified"]
        amount = str(Decimal(company["gross"]) / 100)
        data = {"amount": amount, "reference": "e2e-repayment",
                "instrument": {"type": "card", "customer_id": company["customer"], "payment_token": company["token"]}}
        draft = machine(client, collect, "POST", COLLECTIONS, data, idempotency="e2e-repayment")
        assert machine(client, collect, "POST", COLLECTIONS, data, idempotency="e2e-repayment") == draft
        reservation = {**CONFIRM, "loan_reference": shared_loan, "draft_id": draft["id"],
                       "expected_snapshot_version": 1, "expected_snapshot_fingerprint": snapshot["fingerprint"],
                       "expected_installment_version": 0}
        held = machine(client, collect, "POST", COLLECTIONS + "/payfac-loan-holds", reservation)
        assert machine(client, collect, "POST", COLLECTIONS + "/payfac-loan-holds", reservation) == held
        assert held["amount_minor"] == company["gross"] and held["snapshot_fingerprint"] == snapshot["fingerprint"]
        assert held["payfac_route"]["merchant_sub_id"] == company["sub"]
        assert held["reconciliation_status"] == "awaiting_provider_evidence"
        assert not held["payment_verified"] and not held["settlement_verified"] and not held["retry_authorized"]
        assert not held["dispatch_enabled"] and not held["posting_enabled"] and not held["execution_authorized"]
        company.update(draft=draft["id"], hold=held, reservation=reservation)

        # Preview approved commercial rates and match only synthetic split evidence.
        installment_url = base + "/installments/" + company["installment"]
        quote = expect(client.post(installment_url + "/settlement-preview", headers=reviewed_by,
                                   json={**CONFIRM, "provider_cost_minor": 30}))
        assert quote["draft_id"] == draft["id"] and quote["agreement_id"] == company["agreement"]
        assert quote["settlement_model"] == "provider_direct" and quote["operation"] == "recurring"
        assert quote["company_settlement_reference"] == company["settlement"]
        assert quote["commission_account_reference"] == commission_account
        commission = company["gross"] * company["rate"] // 100
        assert quote["commission_minor"] == commission
        default, split = quote["default_separate_invoice"], quote["candidate_direct_split"]
        assert default["company_bank_minor"] == company["gross"] - 30
        assert default["platform_bank_minor"] == 0 and default["illustrative_separate_commission_minor"] == commission
        assert split["company_bank_minor"] == company["gross"] - 30 - commission
        assert split["platform_bank_minor"] == commission and split["illustrative_separate_commission_minor"] == 0
        assert quote["alternatives_mutually_exclusive"] and not quote["split_approved"]
        inert(quote)
        report = {**CONFIRM, "report_reference": str(uuid4()), "company_reference": company["settlement"],
                  "commission_reference": commission_account, "merchant_sub_id": company["sub"],
                  "gross_minor": company["gross"], "provider_cost_minor": 30,
                  "company_bank_minor": split["company_bank_minor"], "platform_bank_minor": commission}
        report_url = installment_url + "/split-reconciliation"
        other = companies[1] if company is companies[0] else companies[0]
        expect(client.post(report_url, headers=reviewed_by,
                           json={**report, "company_reference": other["settlement"]}), 409)
        evidence = expect(client.post(report_url, headers=reviewed_by, json=report), 201)
        assert expect(client.post(report_url, headers=reviewed_by, json=report)) == evidence
        assert evidence["state"] == "synthetic_match" and not evidence["settlement_verified"]
        assert evidence["candidate_direct_split_only"] and not evidence["split_approved"]
        inert(evidence)

        history = machine(client, read, "GET", events_url)
        events = history["items"]
        assert len(events) == 4 and not history["webhook_delivery_enabled"]
        assert all(e["data"]["application_id"] == company["aid"] for e in events)
        for event in events:
            preview = machine(client, read, "GET", events_url + "/" + event["id"] + "/webhook-preview")
            assert verify_preview(preview) == event
            for secret in (company["funding"], company["settlement"], company["account"], commission_account,
                           company["token"], read, submit):
                assert secret not in json.dumps(preview)
        company["event_id"] = events[0]["id"]

        certification_path = base + "/certification-readiness"
        response = client.get(certification_path, headers=reviewed_by)
        assert response.headers["cache-control"] == "no-store"
        cert = expect(response)
        assert cert["merchant_id"] == company["mid"] and cert["application_id"] == company["aid"]
        assert cert["checks"] == {
            "tenant_contract": "local_reviewed", "company_profile": "local_reviewed",
            "initial_master_profile": "local_current", "recurring_mapping": "local_current",
            "commission_destination": "local_reviewed", "commercial_agreement": "local_reviewed",
        }
        assert cert["unexpired_test_credentials"] == {
            "payments:collections:test": 1, READ_SCOPE: 1, SUBMIT_SCOPE: 1,
        }
        assert cert["historical_evidence"] == {
            "installment_routes": 1, "loan_bindings": 1, "fee_quotes": 1, "synthetic_split_reports": 1,
            "disbursement_proposals": 1, "reviewed_disbursements": 1, "beneficiaries": 1,
            "reviewed_beneficiaries": 1, "offline_events": 4,
        }
        assert cert["release_decision"] == "no_go" and len(cert["external_blockers"]) == 8
        assert cert["settlement_model"] == "provider_direct"
        assert not cert["payment_verified"] and not cert["settlement_verified"] and not cert["split_approved"]
        inert(cert)
        assert expect(client.get(certification_path, headers=reviewed_by)) == cert
        for confidential in (company["funding"], company["settlement"], company["account"],
                             company["borrower"], company["token"], company["installment"], shared_loan,
                             commission_account, initial_id, recurring_id, read, submit):
            assert confidential not in response.text
        expect(client.get(certification_path, headers=signed_headers(read, "GET", certification_path)), 401)
        wrong_scope = admin_path(company["mid"], other["aid"]) + "/certification-readiness"
        expect(client.get(wrong_scope, headers=reviewed_by), 404)
        company["certification"] = cert

    alpha, beta = companies
    for own, other in ((alpha, beta), (beta, alpha)):
        # Same UUID cannot leak, rebind, or replace another company's terms.
        read, collect = own["read"], own["collection_key"]
        assert machine(client, read, "GET", loan_url)["principal_minor"] == own["principal"]
        machine(client, read, "GET", PAYFAC + "/beneficiaries/" + other["borrower"], status=404)
        machine(client, read, "GET", events_url + "/" + other["event_id"] + "/webhook-preview", status=404)
        machine(client, collect, "GET", COLLECTIONS + "/" + other["draft"], status=404)
        machine(client, collect, "POST", COLLECTIONS + "/payfac-loan-holds", other["reservation"], status=409)
        assert machine(client, collect, "GET", COLLECTIONS + "/payfac-loan-holds/" + shared_loan) == own["hold"]
        expect(client.get(admin_path(own["mid"], own["aid"]) + "/installments/" +
                          other["installment"] + "/split-reconciliation", headers=reviewed_by), 404)

    # Shutdown of one company blocks new routing but preserves historical evidence.
    alpha_base = admin_path(alpha["mid"], alpha["aid"])
    expect(client.post(alpha_base + "/suspend", headers=reviewed_by))
    machine(client, alpha["collection_key"], "GET", COLLECTIONS + "/payfac-recurring-route-preview", status=409)
    assert not machine(client, alpha["read"], "GET", loan_url + "/readiness")["rehearsal_ready"]
    assert machine(client, alpha["collection_key"], "GET", COLLECTIONS + "/payfac-loan-holds/" + shared_loan) == alpha["hold"]
    assert machine(client, beta["read"], "GET", loan_url + "/readiness")["rehearsal_ready"]
    assert machine(client, beta["collection_key"], "GET", COLLECTIONS +
                   "/payfac-recurring-route-preview")["merchant_sub_id"] == beta["sub"]
    expect(client.post(alpha_base + "/developer-credentials/" + alpha["read_id"] + "/revoke", headers=reviewed_by))
    machine(client, alpha["read"], "GET", events_url, status=401)
    machine(client, alpha["read"], "GET", PAYFAC + "/context", status=401)
    suspended = expect(client.get(alpha_base + "/certification-readiness", headers=reviewed_by))
    assert suspended["checks"]["company_profile"] == "suspended"
    assert suspended["checks"]["recurring_mapping"] == "blocked"
    assert suspended["unexpired_test_credentials"][READ_SCOPE] == 0
    assert suspended["historical_evidence"] == alpha["certification"]["historical_evidence"]
    assert suspended["release_decision"] == "no_go"
    assert expect(client.get(admin_path(beta["mid"], beta["aid"]) + "/certification-readiness",
                             headers=reviewed_by)) == beta["certification"]

    beta_cert_path = admin_path(beta["mid"], beta["aid"]) + "/certification-readiness"
    with Session(engine) as db:
        db.get(ApiKey, beta["submit_id"]).expires_at = datetime.now(timezone.utc) - timedelta(days=1)
        db.commit()
    expired = expect(client.get(beta_cert_path, headers=reviewed_by))
    assert expired["unexpired_test_credentials"][SUBMIT_SCOPE] == 0
    assert expired["historical_evidence"] == beta["certification"]["historical_evidence"]
    beta_base = admin_path(beta["mid"], beta["aid"])
    beta_loan = beta_base + "/disbursements/" + shared_loan
    beta_beneficiary = beta_base + "/beneficiaries/" + beta["borrower"]
    def assert_contract_blocks_current_routes():
        expect(client.get(beta_base + "/route-preview", headers=reviewed_by), 409)
        expect(client.get(beta_base + "/recurring-mapping/route-preview", headers=reviewed_by), 409)
        readiness = expect(client.get(beta_loan + "/readiness", headers=reviewed_by))
        assert not readiness["rehearsal_ready"]
        inert(readiness)
        expect(client.post(beta_base + "/installments/" + beta["installment"] + "/settlement-preview",
                           headers=reviewed_by, json={**CONFIRM, "provider_cost_minor": 30}), 409)
        expect(client.post(beta_base + "/beneficiaries/" + str(uuid4()), headers=reviewed_by,
                           json={**CONFIRM, "account_reference": str(uuid4())}), 409)
        # Historical administrator evidence is still accessible.
        assert expect(client.get(beta_loan, headers=reviewed_by))["state"] == "reviewed"
        assert expect(client.get(beta_beneficiary, headers=reviewed_by))["state"] == "reviewed"
        blocked = expect(client.get(beta_cert_path, headers=reviewed_by))
        assert blocked["checks"]["tenant_contract"] == "blocked"
        assert blocked["checks"]["recurring_mapping"] == "blocked"
        assert blocked["historical_evidence"] == beta["certification"]["historical_evidence"]
        inert(blocked)

    # Exercise every existing-contract eligibility condition without changing
    # the company profile or its historical evidence.
    for field, invalid in (
        ("status", "pending"), ("kyc_status", "pending"), ("custody_mode", "master_shortcode"),
        ("effective_at", datetime.now(timezone.utc) + timedelta(days=1)),
        ("expires_at", datetime.now(timezone.utc) - timedelta(days=1)),
        ("master_merchant_id", alpha["mid"]),
    ):
        with Session(engine) as db:
            contract = db.scalar(select(TenantMerchantContract).where(
                TenantMerchantContract.tenant_merchant_id == beta["mid"]))
            previous = getattr(contract, field)
            setattr(contract, field, invalid)
            db.commit()
        assert_contract_blocks_current_routes()
        with Session(engine) as db:
            contract = db.scalar(select(TenantMerchantContract).where(
                TenantMerchantContract.tenant_merchant_id == beta["mid"]))
            setattr(contract, field, previous)
            db.commit()
        assert expect(client.get(beta_loan + "/readiness", headers=reviewed_by))["rehearsal_ready"]

    # Rotate only recurring credentials; historical financial evidence never moves
    # to the new route version, including when the real migrated DB is used.
    recurring_profile = f"{API}/admin/iveri/merchants/{master_id}/applications/{recurring_id}/environment-profiles/sandbox"
    expect(client.put(recurring_profile, headers=proposed_by, json={
        "expected_version": 1, "certificate_id": str(uuid4()),
        "provider_application_id": str(uuid4()), "authentication": "legacy",
        "currency": "LSL", "products": ["recurring"],
    }))
    mapping_url = beta_base + "/recurring-mapping"
    expect(client.get(mapping_url + "/route-preview", headers=reviewed_by), 409)
    renew = {"expected_previous_version": 1, "expected_recurring_profile_version": 2}
    renewed = expect(client.post(mapping_url + "/renew", headers=proposed_by, json=renew), 201)
    assert renewed["mapping_state"] == "pending"
    expect(client.post(mapping_url + "/review", headers=reviewed_by), 409)
    expect(client.post(mapping_url + "/review", headers=proposed_by,
                       json={"expected_recurring_profile_version": 2}), 409)
    expect(client.post(mapping_url + "/review", headers=reviewed_by,
                       json={"expected_recurring_profile_version": 2}))
    route = machine(client, beta["collection_key"], "GET", COLLECTIONS + "/payfac-recurring-route-preview")
    assert route["merchant_sub_id"] == beta["sub"]
    inert(route)
    past = expect(client.get(mapping_url + "/history", headers=reviewed_by))["history"]
    assert [(row["recurring_profile_version"], row["replacement_profile_version"]) for row in past] == [(1, 2)]
    assert past[0]["proposed_by"] == proposer and past[0]["reviewed_by"] == reviewer
    assert machine(client, beta["collection_key"], "GET", COLLECTIONS +
                   "/payfac-loan-holds/" + shared_loan) == beta["hold"]
    historical = expect(client.get(beta_base + "/installments/" + beta["installment"] +
                                   "/split-reconciliation", headers=reviewed_by))
    assert historical["state"] == "synthetic_match"
    expect(client.post(beta_base + "/installments/" + beta["installment"] + "/settlement-preview",
                       headers=reviewed_by, json={**CONFIRM, "provider_cost_minor": 30}), 409)
    assert expect(client.get(beta_cert_path, headers=reviewed_by))["historical_evidence"] == beta["certification"]["historical_evidence"]

    # Rotate the initial master role. A separate company approval is required;
    # its submerchant and synthetic destinations stay unchanged.
    master_profile = f"{API}/admin/iveri/merchants/{master_id}/applications/{initial_id}/environment-profiles/sandbox"
    expect(client.put(master_profile, headers=proposed_by, json={
        "expected_version": 1, "certificate_id": str(uuid4()),
        "provider_application_id": str(uuid4()), "authentication": "legacy",
        "currency": "LSL", "products": ["collections"],
    }))
    company_renewal = {"expected_previous_version": 1, "expected_master_profile_version": 2}
    expect(client.get(beta_base + "/route-preview", headers=reviewed_by), 409)
    expect(client.post(alpha_base + "/renew", headers=proposed_by,json=company_renewal),409)
    prior_profile = expect(client.get(beta_base,headers=reviewed_by))
    prior_loan = expect(client.get(beta_loan,headers=reviewed_by))
    prior_beneficiary = expect(client.get(beta_beneficiary,headers=reviewed_by))
    expect(client.post(beta_beneficiary+"/renew",headers=proposed_by,json=company_renewal),409)
    proposal = expect(client.post(beta_base+"/renew",headers=proposed_by,json=company_renewal),201)
    assert proposal == {**prior_profile,"master_profile_version":2,"state":"pending"}
    expect(client.get(beta_base+"/recurring-mapping/route-preview",headers=reviewed_by),409)
    expect(client.post(beta_base+"/review",headers=reviewed_by),409)
    expect(client.post(beta_base+"/review",headers=proposed_by,json={"expected_master_profile_version":2}),409)
    expect(client.post(beta_base+"/review",headers=reviewed_by,json={"expected_master_profile_version":1}),409)
    approved = expect(client.post(beta_base+"/review",headers=reviewed_by,json={"expected_master_profile_version":2}))
    assert approved["state"] == "reviewed"
    inert(approved)
    assert expect(client.get(beta_base+"/route-preview",headers=reviewed_by))["master_profile_version"] == 2
    route = machine(client,beta["collection_key"],"GET",COLLECTIONS+"/payfac-recurring-route-preview")
    assert route["merchant_sub_id"] == beta["sub"]
    inert(route)
    assert expect(client.get(beta_loan,headers=reviewed_by)) == prior_loan
    assert expect(client.get(beta_beneficiary,headers=reviewed_by)) == prior_beneficiary
    assert not expect(client.get(beta_loan+"/readiness",headers=reviewed_by))["rehearsal_ready"]
    expect(client.post(beta_beneficiary,headers=reviewed_by,json={**CONFIRM,"account_reference":beta["account"]}),409)
    past = expect(client.get(beta_base+"/history",headers=reviewed_by))["history"]
    assert len(past) == 1 and past[0]["master_profile_version"] == 1
    assert past[0]["replacement_profile_version"] == 2
    assert past[0]["sub_id"] == beta["sub"] and past[0]["funding_reference"] == beta["funding"]
    assert past[0]["proposed_by"] == proposer and past[0]["reviewed_by"] == reviewer
    assert machine(client,beta["collection_key"],"GET",COLLECTIONS+"/payfac-loan-holds/"+shared_loan) == beta["hold"]
    assert expect(client.get(beta_base+"/installments/"+beta["installment"]+"/split-reconciliation",headers=reviewed_by)) == historical
    expect(client.post(beta_base+"/installments/"+beta["installment"]+"/settlement-preview",
                       headers=reviewed_by,json={**CONFIRM,"provider_cost_minor":30}),409)
    renewed_cert = expect(client.get(beta_cert_path,headers=reviewed_by))
    assert renewed_cert["checks"]["commission_destination"] == "blocked"
    assert renewed_cert["historical_evidence"] == beta["certification"]["historical_evidence"]

    # Commission renewal is independent of company renewal, preserves its
    # synthetic reference, and cannot reprice an existing frozen route.
    previous_destination = expect(client.get(destination, headers=reviewed_by))
    renewed_destination = expect(client.post(destination + "/renew", headers=proposed_by,
        json=company_renewal), 201)
    assert renewed_destination == {**previous_destination, "master_profile_version": 2, "state": "pending"}
    inert(renewed_destination)
    expect(client.post(destination + "/renew", headers=proposed_by, json=company_renewal), 409)
    assert expect(client.get(beta_cert_path, headers=reviewed_by))["checks"]["commission_destination"] == "blocked"
    expect(client.post(destination + "/review", headers=reviewed_by), 409)
    expect(client.post(destination + "/review", headers=proposed_by,
        json={"expected_master_profile_version": 2}), 409)
    expect(client.post(destination + "/review", headers=reviewed_by,
        json={"expected_master_profile_version": 1}), 409)
    approved_destination = expect(client.post(destination + "/review", headers=reviewed_by,
        json={"expected_master_profile_version": 2}))
    assert approved_destination == {**renewed_destination, "state": "reviewed"}
    inert(approved_destination)
    past = expect(client.get(destination + "/history", headers=reviewed_by))["history"]
    assert len(past) == 1
    assert past[0]["account_reference"] == commission_account
    assert past[0]["master_profile_version"] == 1 and past[0]["replacement_profile_version"] == 2
    assert past[0]["state"] == "reviewed" and past[0]["proposed_by"] == proposer
    assert past[0]["reviewed_by"] == reviewer and past[0]["superseded_by"] == proposer
    inert(past[0])
    assert expect(client.get(destination + "/history?before_version=1", headers=reviewed_by))["history"] == []
    updated_cert = expect(client.get(beta_cert_path, headers=reviewed_by))
    assert updated_cert["checks"]["commission_destination"] == "local_reviewed"
    assert updated_cert["historical_evidence"] == beta["certification"]["historical_evidence"]
    assert updated_cert["release_decision"] == "no_go"
    assert expect(client.get(beta_base+"/installments/"+beta["installment"]+"/split-reconciliation",
        headers=reviewed_by)) == historical
    expect(client.post(beta_base+"/installments/"+beta["installment"]+"/settlement-preview",
        headers=reviewed_by, json={**CONFIRM,"provider_cost_minor":30}),409)

    # A renewed beneficiary is independently approved on the same account;
    # only new instructions at the current version can match it.
    expect(client.post(beta_beneficiary+"/renew",headers=proposed_by,
        json={**company_renewal,"account_reference":str(uuid4())}),422)
    expect(client.post(beta_beneficiary+"/renew",headers=proposed_by,
        json={**company_renewal,"expected_previous_version":2}),409)
    expect(client.post(beta_beneficiary+"/renew",headers=proposed_by,
        json={**company_renewal,"expected_master_profile_version":3}),409)
    wrong_beneficiary = alpha_base + "/beneficiaries/" + beta["borrower"]
    expect(client.post(wrong_beneficiary+"/renew",headers=proposed_by,json=company_renewal),404)
    expect(client.get(wrong_beneficiary+"/history",headers=reviewed_by),404)
    expect(client.post(alpha_base+"/beneficiaries/"+alpha["borrower"]+"/renew",
        headers=proposed_by,json=company_renewal),409)
    renewed_ben = expect(client.post(beta_beneficiary+"/renew",headers=proposed_by,json=company_renewal),201)
    assert renewed_ben == {**prior_beneficiary,"master_profile_version":2,"state":"pending"}
    inert(renewed_ben)
    expect(client.post(beta_beneficiary+"/renew",headers=proposed_by,json=company_renewal),409)
    expect(client.post(beta_beneficiary+"/review",headers=reviewed_by),409)
    expect(client.post(beta_beneficiary+"/review",headers=proposed_by,json={"expected_master_profile_version":2}),409)
    expect(client.post(beta_beneficiary+"/review",headers=reviewed_by,json={"expected_master_profile_version":1}),409)
    new_loan = beta_base + "/disbursements/" + str(uuid4())
    new_terms = {**CONFIRM,"borrower_reference":beta["borrower"],"principal_minor":beta["principal"],
                 "commission_bps":200,"provider_cost_minor":35}
    expect(client.post(beta_loan,headers=proposed_by,json=new_terms),409)
    expect(client.post(new_loan,headers=proposed_by,json=new_terms),201)
    expect(client.post(new_loan+"/review",headers=reviewed_by))
    assert expect(client.get(new_loan+"/readiness",headers=reviewed_by))["readiness_reason"] == "beneficiary_not_reviewed"
    approved_ben = expect(client.post(beta_beneficiary+"/review",headers=reviewed_by,
        json={"expected_master_profile_version":2}))
    assert approved_ben == {**renewed_ben,"state":"reviewed"}
    past = expect(client.get(beta_beneficiary+"/history",headers=reviewed_by))["history"]
    assert len(past) == 1 and past[0]["master_profile_version"] == 1
    assert past[0]["replacement_profile_version"] == 2 and past[0]["account_reference"] == beta["account"]
    assert past[0]["funding_reference"] == beta["funding"] and past[0]["sub_id"] == beta["sub"]
    assert past[0]["state"] == "reviewed" and past[0]["proposed_by"] == beta["submit_id"]
    assert past[0]["reviewed_by"] == reviewer and past[0]["superseded_by"] == proposer
    inert(past[0])
    assert expect(client.get(beta_beneficiary+"/history?before_version=1",headers=reviewed_by))["history"] == []
    assert expect(client.get(beta_loan,headers=reviewed_by)) == prior_loan
    assert not expect(client.get(beta_loan+"/readiness",headers=reviewed_by))["rehearsal_ready"]
    ready = expect(client.get(new_loan+"/readiness",headers=reviewed_by))
    assert ready["rehearsal_ready"] and ready["beneficiary_account_reference"] == beta["account"]
    inert(ready)
    events = machine(client,beta["read"],"GET",events_url)["items"]
    renewed_events = [e for e in events if e["type"] == "payfac.rehearsal.beneficiary.renewed"]
    assert len(renewed_events) == 1 and renewed_events[0]["data"]["master_profile_version"] == 2
    assert renewed_events[0]["data"]["state"] == "pending"
    assert beta["account"] not in json.dumps(renewed_events)
    assert beta["funding"] not in json.dumps(renewed_events)
    history_counts = {**beta["certification"]["historical_evidence"],
        "disbursement_proposals":2,"reviewed_disbursements":2,"offline_events":8}
    assert expect(client.get(beta_cert_path,headers=reviewed_by))["historical_evidence"] == history_counts
    # All earlier counts are preserved except the four new offline lifecycle events
    # and the explicitly proposed and reviewed new loan.
    beta["certification"]["historical_evidence"] = history_counts

    expect(client.post(NETWORK + "/tenants/" + beta["mid"] + "/suspend", headers=reviewed_by))
    assert_contract_blocks_current_routes()
    machine(client, beta["collection_key"], "GET", COLLECTIONS + "/payfac-recurring-route-preview", status=403)
    machine(client, beta["read"], "GET", loan_url + "/readiness", status=403)
    master_profile = f"{API}/admin/iveri/merchants/{master_id}/applications/{initial_id}/environment-profiles/sandbox"
    expect(client.post(master_profile + "/revoke", headers=reviewed_by, json={"expected_version": 2}))
    stale = expect(client.get(beta_cert_path, headers=reviewed_by))
    assert stale["checks"]["initial_master_profile"] == "blocked"
    assert stale["checks"]["recurring_mapping"] == "blocked"
    assert stale["checks"]["commission_destination"] == "blocked"
    assert stale["historical_evidence"] == beta["certification"]["historical_evidence"]
    assert stale["release_decision"] == "no_go"
    inert(stale)

    # Persistent synthetic evidence exists exactly once, with no financial side effects.
    with Session(engine) as db:
        for model in (IVeriPayfacProfile, IVeriPayfacBeneficiary,
                      CollectionDraft, CardInstallment, LenderRepaymentSnapshot, LoanRepaymentHold,
                      IVeriPayfacLoanBinding, IVeriPayfacInstallmentRoute,
                      CardInstallmentFeeSnapshot, IVeriPayfacSplitEvidence):
            assert db.scalar(select(func.count()).select_from(model)) == 2, model.__name__
        assert db.scalar(select(func.count()).select_from(IVeriPayfacDisbursement)) == 3
        assert db.scalar(select(func.count()).select_from(Event).where(
            Event.event_type.like("payfac.rehearsal.%"))) == 12
        assert not db.scalar(select(PlatformMerchantSettings)).shared_custody_enabled
        for company in companies:
            token = db.get(PaymentToken, company["token_id"])
            assert token.ciphertext == company["token_ciphertext"] and token.version == 0
            route = db.get(IVeriPayfacInstallmentRoute, company["installment"])
            assert route.application_id == company["aid"] and route.draft_id == company["draft"]
            assert route.settlement_model == "provider_direct"
            assert route.recurring_profile_version == 1 and route.initial_profile_version == 1
        for model in (PaymentIntent, ProviderTransaction, ProviderOperation, Payout, Transfer,
                      Settlement, SettlementInstruction, JournalEntry, JournalLine, LedgerEntry,
                      FundingLedgerEntry, IVeriSyntheticInvoice, WebhookDelivery):
            assert db.scalar(select(func.count()).select_from(model)) == 0, model.__name__
