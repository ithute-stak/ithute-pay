"""Atomic test request persistence; independent of financial execution."""
from datetime import date, datetime, timezone
import hashlib
import json
import re

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from core.developer_scopes import LENDING_MPESA_REQUEST_SCOPE
from database.models import ApiKey, Application, LendingCompanyBinding, LendingMpesaRequest, Merchant, TenantMerchantContract
from services.audit import write_audit
from services.lending_request_events import record
from services.lending_company import binding_active, utc
from services.lending_mpesa_preflight import (
    CheckoutPreflight, DisbursementPreflight, FALSE_FLAGS, checkout_preflight, disbursement_preflight,
)

KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,79}$")


def _locked_context(db, ctx, binding_id):
    """Serialize company operations and recheck current credential/contract.

    Lock order matches existing company plan and tenant app/credential flows.
    The request is not a fund hold or permission to dispatch.
    """
    def locked(model, *where):
        return db.scalar(select(model).where(*where).execution_options(populate_existing=True).with_for_update())
    merchant = locked(Merchant, Merchant.id == ctx.merchant.id)
    application = locked(Application, Application.id == ctx.application.id)
    contract = locked(TenantMerchantContract, TenantMerchantContract.tenant_merchant_id == ctx.merchant.id)
    binding = locked(LendingCompanyBinding, LendingCompanyBinding.id == binding_id)
    key = locked(ApiKey, ApiKey.id == ctx.api_key.id)
    now = datetime.now(timezone.utc)
    if (not merchant or merchant.status != "active" or not application
            or application.merchant_id != merchant.id or not binding_active(db, binding, application, contract)
            or not key or key.application_id != application.id or key.revoked_at is not None
            or key.expires_at is None or utc(key.expires_at) <= now or not key.prefix.startswith("ipb_test_")
            or key.scopes != [LENDING_MPESA_REQUEST_SCOPE]):
        raise ValueError("Unavailable reviewed test application or key")
    return merchant, application, binding, key


def owned_query(ctx, binding):
    return select(LendingMpesaRequest).where(
        LendingMpesaRequest.merchant_id == ctx.merchant.id,
        LendingMpesaRequest.application_id == ctx.application.id,
        LendingMpesaRequest.binding_id == binding.id,
        LendingMpesaRequest.environment == "test")


def _preflight(db, row_kind, terms, merchant_id, application_id, binding, today, exclude_request_id=None):
    schema = DisbursementPreflight if row_kind == "disbursement" else CheckoutPreflight if row_kind == "checkout" else None
    if schema is None:
        raise ValueError("Unknown lending request kind")
    data = schema.model_validate(terms)
    fn = disbursement_preflight if row_kind == "disbursement" else checkout_preflight
    return fn(db, merchant_id=merchant_id, application_id=application_id, binding=binding,
              data=data, today=today, exclude_request_id=exclude_request_id)


def _fingerprint(kind, terms, binding):
    material = {"kind": kind, "terms": terms, "binding_id": binding.id,
                "merchant_id": binding.merchant_id, "application_id": binding.application_id}
    return hashlib.sha256(json.dumps(material, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def create_request(db, *, ctx, binding, kind, data, key, today: date):
    if not KEY.fullmatch(key):
        raise ValueError("Valid idempotency key required")
    merchant, app, binding, credential = _locked_context(db, ctx, binding.id)
    terms = data.model_dump(mode="json")
    terms["reference"] = terms["reference"].upper()
    fingerprint = _fingerprint(kind, terms, binding)
    lookup = owned_query(ctx, binding).where(LendingMpesaRequest.idempotency_key == key)
    original = db.scalar(lookup)
    if original is not None:
        if original.request_fingerprint != fingerprint:
            raise ValueError("Idempotency key already used with different terms")
        return original
    preflight = _preflight(db, kind, terms, merchant.id, app.id, binding, today)
    if not preflight["configuration_and_reference_checks_passed"] or not preflight.get("routing_fingerprint"):
        raise ValueError("Preflight blocked; inspect the original request or preview")
    try:
        with db.begin_nested():
            row = LendingMpesaRequest(binding_id=binding.id, merchant_id=merchant.id,
                application_id=app.id, customer_id=terms["customer_id"], submitted_by_key_id=credential.id,
                environment="test", kind=kind, purpose=terms["purpose"], loan_reference=terms["loan_reference"],
                reference=terms["reference"], idempotency_key=key, request_fingerprint=fingerprint,
                amount_minor=terms["amount_minor"], currency="LSL", terms=terms, preflight_snapshot=preflight)
            db.add(row); db.flush()
            record(db, row)
            write_audit(db, actor_type="api_key", actor_id=credential.id, action="lending_mpesa.request_prepared",
                        resource_type="lending_mpesa_request", resource_id=row.id, merchant_id=merchant.id,
                        metadata={"application_id": app.id, "kind": kind, "test_only": True})
            return row
    except IntegrityError:
        # A concurrent matching retry may converge on the original record.
        original = db.scalar(lookup)
        if original is not None and original.request_fingerprint == fingerprint:
            return original
        raise ValueError("Conflicting lending request; recover the original reference") from None


def cancel_request(db, *, ctx, binding, request_id, expected_version):
    merchant, app, binding, credential = _locked_context(db, ctx, binding.id)
    row = db.scalar(owned_query(ctx, binding).where(LendingMpesaRequest.id == request_id).with_for_update())
    if row is None:
        return None
    if row.status == "cancelled" and expected_version in (0, row.version):
        return row
    if row.status != "prepared" or row.version != expected_version:
        raise ValueError("Local request version conflict")
    row.status = "cancelled"
    row.version = 1
    row.cancelled_by_key_id = credential.id
    row.cancelled_at = datetime.now(timezone.utc)
    db.flush()
    record(db, row)
    write_audit(db, actor_type="api_key", actor_id=credential.id, action="lending_mpesa.request_cancelled",
                resource_type="lending_mpesa_request", resource_id=row.id, merchant_id=merchant.id,
                metadata={"application_id": app.id, "kind": row.kind, "test_only": True})
    return row


def request_payload(row, binding):
    result = {
        "id": row.id, "source": "local_lending_request", "environment": "test",
        "merchant_id": row.merchant_id, "application_id": row.application_id,
        "platform": binding.platform, "external_company_id": binding.external_company_id,
        "customer_id": row.customer_id, "loan_reference": row.loan_reference,
        "kind": row.kind, "purpose": row.purpose, "reference": row.reference,
        "amount_minor": row.amount_minor, "currency": row.currency,
        "status": row.status, "version": row.version, "created_at": utc(row.created_at).isoformat(),
        "cancelled_at": utc(row.cancelled_at).isoformat() if row.cancelled_at else None,
        "estimated_commission_minor": row.preflight_snapshot.get("estimated_commission_minor"),
        "agreement_version": row.preflight_snapshot.get("agreement_version"),
        "persisted": True, "request_identity_reserved": True,
        "loan_request_open": row.status == "prepared",
        "checkout_issued": False, "payout_created": False, "retry_authorized": False,
        "funds_reserved": False, "loan_approval_verified": False, **FALSE_FLAGS,
    }
    # This is local request-identity idempotency, not a provider operation
    # reservation. The generic idempotency_reserved flag stays false.
    return result


def reconcile_request(db, *, ctx, binding, row, today: date):
    """Re-evaluate local evidence without mutating or querying the provider."""
    result = request_payload(row, binding)
    result.update(assessment="cancelled_locally", blockers=[], current_preflight=None,
                  routing_unchanged=None, reconciliation_complete=False)
    if row.status == "cancelled":
        return result
    try:
        if _fingerprint(row.kind, row.terms, binding) != row.request_fingerprint:
            raise ValueError("Stored terms mismatch")
        # The independently constrained columns must agree with the immutable
        # fingerprinted terms even in the event of an inconsistent DB row.
        if (row.terms.get("reference") != row.reference or row.terms.get("customer_id") != row.customer_id
                or row.terms.get("loan_reference") != row.loan_reference or row.terms.get("purpose") != row.purpose
                or row.terms.get("amount_minor") != row.amount_minor or row.terms.get("currency") != row.currency):
            raise ValueError("Stored terms mismatch")
        current = _preflight(db, row.kind, row.terms, ctx.merchant.id, ctx.application.id,
            binding, today, exclude_request_id=row.id)
    except (ValueError, TypeError):
        result.update(assessment="review_required", blockers=["current_lender_or_request_terms_unavailable"])
        return result
    unchanged = bool(current.get("routing_fingerprint") and
                     current["routing_fingerprint"] == row.preflight_snapshot.get("routing_fingerprint"))
    blockers = list(current["blockers"])
    if not unchanged:
        blockers.append("routing_or_commercial_terms_changed")
    result.update(assessment="review_required" if blockers else "local_preflight_current",
                  blockers=list(dict.fromkeys(blockers)), routing_unchanged=unchanged,
                  # Only the whitelist returned by the preflight is included.
                  current_preflight=current)
    return result
