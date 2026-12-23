"""Smoke-test the full Alembic history on disposable PostgreSQL.

This never connects to production. Set DATABASE_URL to a disposable local CI
database before running. Do not run against any existing non-test database.
"""
from __future__ import annotations

import os
import subprocess
import sys

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

url = make_url(os.environ["DATABASE_URL"])
if (url.get_backend_name() != "postgresql"
        or url.host not in {"127.0.0.1", "localhost"}
        or url.database != "ithute_migration_smoke"):
    raise SystemExit("Refusing migration test against non-disposable PostgreSQL")


def alembic(*args):
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=os.path.dirname(os.path.dirname(__file__)),
        env=os.environ.copy(), check=True, text=True,
    )
    return result.returncode


alembic("upgrade", "head")
engine = create_engine(url, pool_pre_ping=True)
with engine.connect() as db:
    columns = {column["name"] for column in inspect(db).get_columns(
        "tenant_reconciliation_push_deliveries"
    )}
    assert "manual_retries" in columns, columns
    assert "attempts" in columns, columns
    versions = db.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
    assert versions == ["0079_ipay_sandbox_3ds"], versions
    links = inspect(db)
    assert links.get_foreign_keys("ipay_sandbox_cards")[0]["referred_table"] == "ipay_customer_links"
    assert links.get_foreign_keys("ipay_sandbox_3ds")[0]["referred_table"] == "ipay_sandbox_cards"
    assert {"uq_ipay_link_subject", "uq_ipay_link_account", "uq_ipay_link_borrower"} <= {
        c["name"] for c in links.get_unique_constraints("ipay_customer_links")}
    assert any(c["constrained_columns"] == ["customer_id", "application_id"]
               for c in links.get_foreign_keys("ipay_customer_links"))
    cards = inspect(db)
    assert cards.get_pk_constraint("iveri_customer_cards")["constrained_columns"] == ["id"]
    assert any(c["column_names"] == ["session_digest"]
               for c in cards.get_unique_constraints("iveri_customer_cards"))
    assert "ck_iveri_card_mask" in {c["name"] for c in cards.get_check_constraints("iveri_customer_cards")}
    draft = inspect(db)
    capture = "iveri_live_captures"
    assert draft.get_pk_constraint(capture)["constrained_columns"] == ["id"]
    assert {("consent_id",), ("request_id",)} <= {
        tuple(c["column_names"]) for c in draft.get_unique_constraints(capture)}
    assert "ck_iveri_capture_state" in {c["name"] for c in draft.get_check_constraints(capture)}
    assert any(f["constrained_columns"] == ["customer_id", "application_id"]
               and f["referred_table"] == "payment_customers"
               for f in draft.get_foreign_keys(capture))
    assert draft.get_pk_constraint("lending_mpesa_requests")["constrained_columns"] == ["id"]
    assert {"uq_lending_request_key", "uq_lending_request_reference"} <= {c["name"] for c in draft.get_unique_constraints("lending_mpesa_requests")}
    assert {"ck_lending_request_test_amount", "ck_lending_request_kind", "ck_lending_request_identifiers", "ck_lending_request_lifecycle"} <= {c["name"] for c in draft.get_check_constraints("lending_mpesa_requests")}
    assert "fk_lending_request_customer_scope" in {c["name"] for c in draft.get_foreign_keys("lending_mpesa_requests")}
    active_guard = next(c for c in draft.get_indexes("lending_mpesa_requests") if c["name"] == "uq_lending_open_loan")
    assert active_guard["unique"] and active_guard["column_names"] == ["merchant_id", "loan_reference"]
    assert "prepared" in str(active_guard["dialect_options"]["postgresql_where"])
    assert draft.get_pk_constraint("lending_company_bindings")["constrained_columns"] == ["id"]
    assert {("platform", "external_company_id", "environment"), ("merchant_id",), ("application_id",), ("contract_id",)} <= {
        tuple(c["column_names"]) for c in draft.get_unique_constraints("lending_company_bindings")
    }
    assert {"ck_lending_company_test_only", "ck_lending_company_status", "ck_lending_company_reviewed"} <= {
        c["name"] for c in draft.get_check_constraints("lending_company_bindings")
    }
    assert {("merchant_id",), ("application_id",), ("contract_id",)} <= {
        tuple(c["constrained_columns"]) for c in draft.get_foreign_keys("lending_company_bindings")
        if c.get("options", {}).get("ondelete") == "RESTRICT"
    }
    assert draft.get_pk_constraint("mpesa_certification_evidence")["constrained_columns"] == ["id"]
    assert draft.get_pk_constraint("mpesa_certification_reviews")["constrained_columns"] == ["id"]
    assert {"uq_mpesa_cert_request", "uq_mpesa_cert_reference"} <= {c["name"] for c in draft.get_unique_constraints("mpesa_certification_evidence")}
    assert "uq_mpesa_cert_review_revision" in {c["name"] for c in draft.get_unique_constraints("mpesa_certification_reviews")}
    assert {"ck_mpesa_cert_env", "ck_mpesa_cert_product", "ck_mpesa_cert_category", "ck_mpesa_cert_dates"} <= {c["name"] for c in draft.get_check_constraints("mpesa_certification_evidence")}
    assert {"ck_mpesa_cert_review_transition", "ck_mpesa_cert_review_reason"} <= {c["name"] for c in draft.get_check_constraints("mpesa_certification_reviews")}
    assert draft.get_pk_constraint("mpesa_direct_disbursement_plans")["constrained_columns"] == ["id"]
    assert {"uq_mpesa_b2c_plan_request_key", "uq_mpesa_b2c_plan_business_ref"} <= {c["name"] for c in draft.get_unique_constraints("mpesa_direct_disbursement_plans")}
    assert {"ck_mpesa_b2c_plan_two_person_review", "ck_mpesa_b2c_plan_amount", "ck_mpesa_b2c_plan_distinct_codes"} <= {c["name"] for c in draft.get_check_constraints("mpesa_direct_disbursement_plans")}
    assert draft.get_pk_constraint("mpesa_direct_b2b_requests")["constrained_columns"] == ["id"]
    assert {"uq_mpesa_b2b_request_key", "uq_mpesa_b2b_business_ref"} <= {c["name"] for c in draft.get_unique_constraints("mpesa_direct_b2b_requests")}
    assert {"ck_mpesa_b2b_two_person_review", "ck_mpesa_b2b_amount", "ck_mpesa_b2b_distinct_codes"} <= {c["name"] for c in draft.get_check_constraints("mpesa_direct_b2b_requests")}
    assert draft.get_pk_constraint("iveri_payfac_beneficiary_history")["constrained_columns"] == ["application_id", "borrower_reference", "master_profile_version"]
    assert {"ck_payfac_ben_history_scope", "ck_payfac_ben_history_version", "ck_payfac_ben_history_review"} <= {c["name"] for c in draft.get_check_constraints("iveri_payfac_beneficiary_history")}
    assert draft.get_pk_constraint("iveri_payfac_commission_history")["constrained_columns"] == ["master_application_id", "master_profile_version"]
    assert {"ck_payfac_comm_history_version", "ck_payfac_comm_history_review"} <= {c["name"] for c in draft.get_check_constraints("iveri_payfac_commission_history")}
    assert draft.get_pk_constraint("iveri_payfac_profile_history")["constrained_columns"] == ["application_id", "master_profile_version"]
    assert {"ck_payfac_profile_history_scope", "ck_payfac_profile_history_version", "ck_payfac_profile_history_review"} <= {c["name"] for c in draft.get_check_constraints("iveri_payfac_profile_history")}
    assert draft.get_pk_constraint("iveri_payfac_recurring_mapping_history")["constrained_columns"] == ["application_id", "recurring_profile_version"]
    assert {"ck_payfac_rec_history_scope", "ck_payfac_rec_history_version", "ck_payfac_rec_history_review"} <= {c["name"] for c in draft.get_check_constraints("iveri_payfac_recurring_mapping_history")}
    assert draft.get_pk_constraint("iveri_payfac_beneficiaries")["constrained_columns"] == ["application_id", "borrower_reference"]
    assert "uq_payfac_beneficiary_account" in {c["name"] for c in draft.get_unique_constraints("iveri_payfac_beneficiaries")}
    assert {"ck_payfac_beneficiary_route", "ck_payfac_beneficiary_review"} <= {c["name"] for c in draft.get_check_constraints("iveri_payfac_beneficiaries")}
    assert draft.get_pk_constraint("iveri_payfac_disbursements")["constrained_columns"] == ["merchant_id", "loan_reference"]
    assert {"ck_payfac_disbursement_route", "ck_payfac_disbursement_amounts", "ck_payfac_disbursement_review"} <= {c["name"] for c in draft.get_check_constraints("iveri_payfac_disbursements")}
    assert draft.get_pk_constraint("iveri_payfac_commission_destinations")["constrained_columns"] == ["master_application_id"]
    assert draft.get_pk_constraint("iveri_payfac_split_evidence")["constrained_columns"] == ["installment_id"]
    assert "uq_payfac_split_report" in {c["name"] for c in draft.get_unique_constraints("iveri_payfac_split_evidence")}
    assert "ck_payfac_split_amounts" in {c["name"] for c in draft.get_check_constraints("iveri_payfac_split_evidence")}
    assert draft.get_pk_constraint("iveri_payfac_loan_bindings")["constrained_columns"] == ["hold_id"]
    assert {"uq_payfac_loan_snapshot","uq_payfac_loan_route"} <= {c["name"] for c in draft.get_unique_constraints("iveri_payfac_loan_bindings")}
    assert "ck_payfac_loan_version" in {c["name"] for c in draft.get_check_constraints("iveri_payfac_loan_bindings")}
    assert draft.get_pk_constraint("iveri_payfac_installment_routes")["constrained_columns"] == ["installment_id"]
    assert "uq_payfac_installment_draft" in {c["name"] for c in draft.get_unique_constraints("iveri_payfac_installment_routes")}
    assert "ck_payfac_installment_rehearsal" in {c["name"] for c in draft.get_check_constraints("iveri_payfac_installment_routes")}
    assert draft.get_pk_constraint('iveri_payfac_recurring_mappings')['constrained_columns'] == ['application_id']
    assert 'ck_payfac_recurring_review' in {c['name'] for c in draft.get_check_constraints('iveri_payfac_recurring_mappings')}
    assert draft.get_pk_constraint('iveri_payfac_profiles')['constrained_columns'] == ['application_id']
    assert 'uq_iveri_payfac_sub_id' in {c['name'] for c in draft.get_unique_constraints('iveri_payfac_profiles')}
    assert "ck_iveri_command_claim_state" in {c["name"] for c in draft.get_check_constraints("iveri_command_claims")}
    assert "ck_sandbox_authorization_versions" in {c["name"] for c in draft.get_check_constraints("sandbox_authorization_evidence")}
    assert draft.get_pk_constraint("sandbox_authorization_evidence")["constrained_columns"]==["consent_id"]
    assert "uq_lender_snapshot_revision" in {c["name"] for c in draft.get_unique_constraints("lender_repayment_snapshots")}
    assert "fk_lender_snapshot_customer_scope" in {c["name"] for c in draft.get_foreign_keys("lender_repayment_snapshots")}
    assert "uq_loan_hold_event_sequence" in {c["name"] for c in draft.get_unique_constraints("loan_repayment_hold_events")}
    assert "uq_loan_repayment_hold" in {c["name"] for c in draft.get_unique_constraints("loan_repayment_holds")}
    assert {"uq_payment_customer_reference","uq_payment_customer_key","uq_payment_customer_scope"} <= {c["name"] for c in draft.get_unique_constraints("payment_customers")}
    assert {"uq_collection_draft_key","uq_collection_draft_reference"} <= {c["name"] for c in draft.get_unique_constraints("collection_drafts")}
    assert {"application_id", "idempotency_key", "reference", "amount_minor", "state", "version"}.issubset({c["name"] for c in draft.get_columns("iveri_transaction_drafts")})
    assert {"uq_iveri_draft_idempotency", "uq_iveri_draft_reference"}.issubset({c["name"] for c in draft.get_unique_constraints("iveri_transaction_drafts")})
    monitoring = {c["name"] for c in inspect(db).get_columns("mpesa_pt_monitor_runs")}
    assert {"merchant_id", "application_id", "bucket_utc", "total", "critical_count"}.issubset(monitoring)
    pt_columns = {column["name"] for column in inspect(db).get_columns("mpesa_pass_through_transactions")}
    assert {"merchant_id", "application_id", "idempotency_key", "funding_status", "onward_status", "refund_status"}.issubset(pt_columns), pt_columns
alembic("upgrade", "head")
# Exercise the older billing schema transition, not just the latest ORM
# bootstrap path. No billing history exists in this disposable database.
with engine.connect() as db:
    assert db.scalar(text("SELECT COUNT(*) FROM iveri_billing_previews"))==0
alembic("downgrade", "0045_iveri_billing_reviews")
with engine.connect() as db:
    inspector=inspect(db)
    assert "revision" not in {c["name"] for c in inspector.get_columns("iveri_billing_previews")}
    assert ["application_id","starts_on"] in [c["column_names"] for c in inspector.get_unique_constraints("iveri_billing_previews")]
alembic("upgrade", "head")
with engine.connect() as db:
    inspector=inspect(db)
    assert {"revision","supersedes_id"} <= {c["name"] for c in inspector.get_columns("iveri_billing_previews")}
    unique=[c["column_names"] for c in inspector.get_unique_constraints("iveri_billing_previews")]
    assert ["application_id","starts_on","revision"] in unique and ["supersedes_id"] in unique
    assert ["application_id","starts_on"] not in unique
    assert db.scalar(text("SELECT version_num FROM alembic_version"))=="0079_ipay_sandbox_3ds"
    assert "ck_iveri_application_isolation" in {c["name"] for c in inspector.get_check_constraints("provider_configurations")}
    assert "ck_iveri_gateway_isolation" in {c["name"] for c in inspector.get_check_constraints("gateway_provider_configurations")}

# Verify actual PostgreSQL writes, not only constraint names. All test rows
# are rolled back together, preserving the disposable migration database.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from database.models import Merchant, Application, ProviderConfiguration, GatewayProviderConfiguration
with Session(engine) as db:
    merchant=Merchant(name="Migration isolation",slug="migration-isolation-fixture")
    db.add(merchant);db.flush()
    application=Application(merchant_id=merchant.id,name="Test",environment="test")
    db.add(application);db.flush()
    config=ProviderConfiguration(merchant_id=merchant.id,application_id=application.id,
        provider="iveri",environment="sandbox",mode="disabled",enabled=False)
    db.add(config);db.flush()
    for change in ({"enabled":True},{"mode":"live"},{"environment":"live"},{"application_id":None}):
        try:
            with db.begin_nested():
                for key,value in change.items():
                    setattr(config,key,value)
                db.flush()
            raise AssertionError("Unsafe iVeri application configuration accepted")
        except IntegrityError:
            pass
    try:
        with db.begin_nested():
            db.add(GatewayProviderConfiguration(provider="iveri",environment="sandbox",
                mode="disabled",enabled=False,active=True))
            db.flush()
        raise AssertionError("Unsafe iVeri gateway activation accepted")
    except IntegrityError:
        pass
    db.rollback()
print("Disposable clean PostgreSQL upgrade, billing revision transition and provider isolation: PASS")
