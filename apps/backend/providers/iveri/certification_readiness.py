"""Read-only evidence inventory for sandbox certification, not bank approval."""
from sqlalchemy import select
from database.models import AuditLog
from database.config.config import settings
from . import environment_profiles as profiles
from .credential_binding import credential_revision
from .sandbox_suite import SUITE_VERSION, CASE_NAMES

EXTERNAL_BLOCKERS = (
    "bank_approved_test_instrument_and_application",
    "nedbank_sandbox_certification",
    "native_authenticated_settlement_report",
    "approved_merchant_commercial_terms",
    "certified_financial_posting",
    "production_activation_approval",
)


def _meta(row):
    return row.metadata_json if row is not None and isinstance(row.metadata_json, dict) else {}


def _current(meta, version, valid):
    return (valid and meta.get("environment") == "sandbox"
            and type(meta.get("profile_version")) is int and meta["profile_version"] == version)


def _result(rows, version, valid, *, command, outcome, flag):
    if not rows:
        return "not_recorded"
    meta = _meta(rows[0])
    if not _current(meta, version, valid):
        return "stale_or_unbound"
    if (meta.get("command") == command and meta.get("authentication") == "legacy"
            and meta.get("outcome") == outcome and meta.get("http_status") == 200
            and meta.get(flag) is False and meta.get("observed_at")):
        return "reported_only"
    return "review_required"


def inventory(db, *, merchant_id, application_id):
    row = profiles.scope(db, merchant_id, application_id, "sandbox")
    local = profiles.summary(row, "sandbox", merchant_id)
    version, valid = local["version"], local["configuration_valid"]
    revision = credential_revision(row.ciphertext) if valid else None

    def observations(action, *, limit=1, merchant_wide=False):
        query = select(AuditLog).where(AuditLog.merchant_id == merchant_id,
            AuditLog.action == action)
        if not merchant_wide:
            query = query.where(AuditLog.resource_id == application_id,
                AuditLog.resource_type == "iveri_environment_profile")
        return db.scalars(query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit)).all()

    suite = observations("iveri.sandbox_suite.completed")
    m = _meta(suite[0]) if suite else {}
    offline = "not_recorded" if not suite else "review_required"
    if (m.get("environment") == "sandbox" and m.get("source") == "offline_fixture"
            and m.get("network_request_sent") is False and m.get("suite_version") == SUITE_VERSION
            and type(m.get("passed")) is int and type(m.get("total")) is int
            and m["passed"] == m["total"] == len(CASE_NAMES)):
        offline = "offline_only"
    gateway = _result(observations("iveri.sandbox_gateway.enquiry"), version, valid,
        command="TransactionStatus", outcome="correlated_test_response", flag="posting_enabled")
    token = _result(observations("iveri.sandbox_tokenization.attempt"), version, valid,
        command="PANToken", outcome="reported_test_token", flag="dispatch_enabled")

    # The one-shot debit reservation is merchant-wide, even after a profile
    # rotation. Never suggest another debit because the selected app has none.
    debits = observations("iveri.sandbox_debit_certification.attempt", limit=2, merchant_wide=True)
    statuses = observations("iveri.sandbox_debit_certification.status", limit=4)
    debit_state = "not_recorded"
    status_state = "not_recorded" if not statuses else "review_required"
    if len(debits) > 1:
        debit_state = "review_required"
    elif debits:
        debit = debits[0]
        m = _meta(debit)
        if debit.resource_id != application_id:
            debit_state = "merchant_attempt_reserved"
        elif (debit.resource_type != "iveri_environment_profile"
                or not _current(m, version, valid) or m.get("credential_revision") != revision):
            debit_state = "stale_or_unbound"
        elif (m.get("amount_minor") == 100 and m.get("currency") == "LSL"
                and m.get("payment_verified") is False and m.get("posting_enabled") is False
                and m.get("live_enabled") is False and m.get("http_status") == 200
                and m.get("provider_code") == "0" and m.get("outcome") == "reported_test_approval"
                and m.get("observed_at") and m.get("reference") and m.get("trace")):
            debit_state = "reported_only"
        else:
            debit_state = "review_required"
        if statuses and debit_state == "stale_or_unbound":
            status_state = "stale_or_unbound"
        elif statuses and debit_state == "reported_only" and len(statuses) <= 3:
            # All observations must consistently refer to the exact original
            # attempt. A conflict or interruption cannot be hidden by a later success.
            if all(_current(s, version, valid) and s.get("debit_audit_id") == debit.id
                    and s.get("reference") == m["reference"] and s.get("trace") == m["trace"]
                    and s.get("original_outcome") == m["outcome"] and s.get("original_code") == "0"
                    and s.get("outcome") == "reported_test_approval" and s.get("provider_code") == "0"
                    and s.get("http_status") == 200 and s.get("observed_at")
                    and s.get("comparison") == "consistent_reported_outcome"
                    for s in map(_meta, statuses)):
                status_state = "reported_only"
    return {"schema_version": 1, "environment": "sandbox", "source": "internal_evidence_inventory",
        "profile_version": version, "profile_valid": valid,
        "checks": {"offline_transaction_suite": offline, "gateway_enquiry": gateway,
            "tokenization": token, "debit_attempt": debit_state, "status_observations": status_state},
        "merchant_debit_attempt_reserved": bool(debits),
        "network_switches": {"readonly": settings.IVERI_SANDBOX_READONLY_ENABLED is True,
            "tokenization": settings.IVERI_SANDBOX_TOKENIZATION_ENABLED is True,
            "debit_test": settings.IVERI_SANDBOX_DEBIT_TEST_ENABLED is True},
        "external_blockers": list(EXTERNAL_BLOCKERS), "release_decision": "no_go",
        "provider_certified": False, "payment_verified": False, "settlement_verified": False,
        "retry_authorized": False, "execution_authorized": False, "dispatch_enabled": False,
        "posting_enabled": False, "live_enabled": False}
