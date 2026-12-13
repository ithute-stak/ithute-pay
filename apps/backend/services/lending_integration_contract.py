"""Developer-facing lending workflow inventory (descriptive, not a grant)."""
from core.developer_scopes import LENDING_MPESA_SCOPE, LENDING_MPESA_REQUEST_SCOPE, RECOVERY_PATH, RECOVERY_SCOPE

COLLECTION_SCOPE = "payments:collections:test"
CUSTOMER_SCOPE = "payments:customers:test"
DISBURSEMENT_SCOPE = "payments:disbursements:test"
SUBMISSION_SCOPE = "payments:disbursements:submit:test"


def lending_integration_contract():
    def api(name, method, path, availability, scope=None, *, idempotency=False):
        return {
            "operation": name,
            "method": method,
            "endpoint": "/api/v1" + path,
            "tenant_availability": availability,
            "required_scope": scope,
            "idempotency_key_required": idempotency,
            "execution_authorized": False,
        }

    def test(name, method, path, scope=COLLECTION_SCOPE, **kwargs):
        return api(name, method, path, "test_rehearsal", scope, **kwargs)

    def existing(name, method, path, **kwargs):
        # Presence in the API does NOT authorize a tenant to use it.
        return api(name, method, path, "existing_api_tenant_locked", **kwargs)

    return {
        "schema_version": "1.0",
        "tenant_isolation": "one_company_one_merchant_environment_specific_application",
        "credential_policy": "per_application_exclusive_payment_scopes",
        "company_identity_source": "authenticated_application_and_merchant",
        "lender_owns": ["loan_approval", "borrower_ownership", "installment_balances",
                         "interest", "fees_due_to_lender", "early_settlement_quote",
                         "loan_top_up", "repayment_allocation", "loan_ledger"],
        "rehearsal_only": True,
        "tenant_live_enabled": False,
        "currency": "LSL",
        "legacy_amount_format": "decimal_major_units",
        "repayment_snapshot_amount_format": "integer_minor_units",
        "operations": [
            existing("repayment", "POST", "/payment-intents", idempotency=True),
            existing("repayment_status", "GET", "/payment-intents/{payment_id}"),
            existing("repayment_status_refresh", "POST", "/payment-intents/{payment_id}/refresh-status"),
            existing("borrower_checkout_or_early_settlement", "POST", "/checkout-sessions", idempotency=True),
            existing("checkout_status", "GET", "/checkout-sessions/{session_id}"),
            existing("payment_link", "POST", "/payment-links", idempotency=True),
            existing("disbursement_quote", "POST", "/payouts/quote"),
            existing("disbursement", "POST", "/payouts", idempotency=True),
            existing("disbursement_status", "GET", "/payouts/{payout_id}"),
            existing("disbursement_status_refresh", "POST", "/payouts/{payout_id}/refresh-status"),
            existing("company_transfer", "POST", "/transfers", idempotency=True),
            existing("mandate_register", "POST", "/mandates", idempotency=True),
            existing("mandate_status", "GET", "/mandates/{mandate_id}"),
            existing("mandate_charge", "POST", "/mandates/{mandate_id}/charges", idempotency=True),
            existing("mandate_cancel", "POST", "/mandates/{mandate_id}/cancel"),
            existing("transaction_status", "GET", "/transactions/{transaction_id}"),
            existing("transaction_refresh", "POST", "/transactions/{transaction_id}/refresh-status"),
            existing("reversal", "POST", "/transactions/{transaction_id}/reversals", idempotency=True),
            existing("company_funding_reconciliation", "GET", "/funding-accounts/reconciliation"),
            test("mpesa_lending_disbursement_preview", "POST", "/payments/lending/mpesa/disbursement-preview", LENDING_MPESA_SCOPE),
            test("mpesa_lending_checkout_preview", "POST", "/payments/lending/mpesa/checkout-preview", LENDING_MPESA_SCOPE),
            test("mpesa_lending_plan_recover", "GET", "/payments/lending/mpesa/disbursement-plans", LENDING_MPESA_SCOPE),
            test("mpesa_lending_plan_status", "GET", "/payments/lending/mpesa/disbursement-plans/{plan_id}", LENDING_MPESA_SCOPE),
            test("mpesa_lending_disbursement_request", "POST", "/payments/lending/mpesa/requests/disbursement", LENDING_MPESA_REQUEST_SCOPE, idempotency=True),
            test("mpesa_lending_checkout_request", "POST", "/payments/lending/mpesa/requests/checkout", LENDING_MPESA_REQUEST_SCOPE, idempotency=True),
            test("mpesa_lending_requests", "GET", "/payments/lending/mpesa/requests", LENDING_MPESA_REQUEST_SCOPE),
            test("mpesa_lending_request_recover", "GET", "/payments/lending/mpesa/requests/recover", LENDING_MPESA_REQUEST_SCOPE),
            test("mpesa_lending_request_status", "GET", "/payments/lending/mpesa/requests/{request_id}", LENDING_MPESA_REQUEST_SCOPE),
            test("mpesa_lending_request_reconciliation", "GET", "/payments/lending/mpesa/requests/{request_id}/reconciliation", LENDING_MPESA_REQUEST_SCOPE),
            test("mpesa_lending_delivery", "GET", "/payments/lending/mpesa/requests/delivery", LENDING_MPESA_REQUEST_SCOPE),
            test("mpesa_lending_events", "GET", "/payments/lending/mpesa/requests/events", LENDING_MPESA_REQUEST_SCOPE),
            test("mpesa_lending_webhook_preview", "GET", "/payments/lending/mpesa/requests/webhook-preview", LENDING_MPESA_REQUEST_SCOPE),
            test("mpesa_lending_reconcile_batch", "POST", "/payments/lending/mpesa/requests/reconcile-batch", LENDING_MPESA_REQUEST_SCOPE),
            test("mpesa_lending_request_cancel", "POST", "/payments/lending/mpesa/requests/{request_id}/cancel", LENDING_MPESA_REQUEST_SCOPE),
            test("customer_register", "POST", "/customers", CUSTOMER_SCOPE, idempotency=True),
            test("collection_draft", "POST", "/payments/collections", idempotency=True),
            test("repayment_preview", "POST", "/payments/collections/loan-repayment-preview"),
            test("lender_snapshot", "POST", "/payments/collections/lender-snapshots"),
            test("lender_snapshot_status", "GET", "/payments/collections/lender-snapshots/{loan_reference}"),
            test("mandate_fixture_register", "POST", "/payments/collections/mpesa-mandate-fixtures"),
            test("mandate_fixture_list", "GET", "/payments/collections/mpesa-mandate-fixtures"),
            test("mandate_fixture_revoke", "POST", "/payments/collections/mpesa-mandate-fixtures/{mandate_id}/revoke"),
            test("bulk_repayment_preview", "POST", "/payments/collections/mpesa-batch-preview"),
            test("collection_schedule", "GET", "/payments/collections/mpesa-collection-schedule"),
            test("card_collection_hold", "POST", "/payments/collections/payfac-loan-holds"),
            test("card_collection_reconciliation", "GET", "/payments/collections/payfac-loan-holds/{loan_reference}"),
            test("beneficiary_submission", "POST", "/payments/payfac/beneficiaries/{borrower_reference}", SUBMISSION_SCOPE),
            test("disbursement_submission", "POST", "/payments/payfac/disbursements/{loan_reference}", SUBMISSION_SCOPE),
            test("disbursement_readiness", "GET", "/payments/payfac/disbursements/{loan_reference}/readiness", DISBURSEMENT_SCOPE),
            test("disbursement_reconciliation", "GET", "/payments/payfac/disbursements/{loan_reference}", DISBURSEMENT_SCOPE),
            test("disbursement_events", "GET", "/payments/payfac/events", DISBURSEMENT_SCOPE),
            api("recover_payment_identity", "POST", RECOVERY_PATH.removeprefix("/api/v1"), "test_read_only", RECOVERY_SCOPE),
            api("event_read", "GET", "/developer/events", "test_read_only", "events:read"),
            api("webhook_endpoint_read", "GET", "/developer/webhook-endpoints", "test_read_only", "webhooks:read"),
            existing("webhook_register", "POST", "/developer/webhook-endpoints"),
            existing("webhook_replay", "POST", "/developer/webhook-deliveries/{delivery_id}/replay"),
        ],
        "limits": {"batch_loans": 50, "schedule_horizon_days": 31, "schedule_page_size": 50},
        "recovery_policy": {
            "use_original_idempotency_key": True,
            "missing_record_means": "unresolved_not_safe_to_retry",
            "local_status_is_financial_evidence": False,
            "provider_refresh_is_separate": True,
        },
    }
