"""Pure collection request preparation; no persistence or dispatch."""
import hashlib
import json
import re
from database.schemas.collections import CollectionRequest


def prepare_collection_contract(request: CollectionRequest, *, merchant_id: str,
                                application_id: str, key: str):
    if not merchant_id or not application_id or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}",key):
        raise ValueError("Invalid application or idempotency identity")
    if type(request) is not CollectionRequest:
        raise ValueError("Validated collection request required")
    # Revalidate serialized data in case an internal caller mutated the model.
    request = CollectionRequest.model_validate(request.model_dump())
    data = request.model_dump(mode="json")
    data["amount"] = format(request.amount,".2f")
    payload = {"merchant_id":merchant_id,"application_id":application_id,
               "operation":"collection","idempotency_key":key,"request":data}
    fingerprint = hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    return {"provider":request.provider,"payment_method":request.instrument.type,
        "currency":request.currency,"amount":data["amount"],"reference":request.reference,
        "fingerprint":fingerprint,"state":"validated_only","dispatch_enabled":False,
        "posting_enabled":False,"persisted":False,
        "blocker":"token_ownership_and_provider_certification_required" if request.provider=="iveri"
                  else "unified_dispatch_not_enabled_use_existing_authorized_api"}


def preview_loan_repayment(data, *, merchant_id, application_id, today):
    """Read-only planning hint; no consent verification, balance synchronization or reservation."""
    from datetime import date
    from database.schemas.collections import LoanRepaymentPreview
    if type(data) is not LoanRepaymentPreview or type(today) is not date or not merchant_id or not application_id:
        raise ValueError("Validated fixture and application scope required")
    data=LoanRepaymentPreview.model_validate(data.model_dump())
    amount=0
    if data.prior_attempt in ("pending","unknown","reported_approved"):
        outcome="reconcile_original"
    elif data.mandate_state!="active":
        outcome="mandate_unavailable"
    elif not data.outstanding_minor or not data.installment_remaining_minor:
        outcome="nothing_due"
    elif data.prior_attempt=="reconciled_paid":
        outcome="refresh_loan_balance"
    elif data.prior_attempt!="none":
        outcome="retry_not_authorized"
    elif date.fromisoformat(data.due_on)!=today:
        outcome="outside_due_date"
    else:
        cap=min(data.requested_minor,data.outstanding_minor,data.installment_remaining_minor,
            data.mandate_remaining_minor,data.mandate_maximum_minor)
        if not cap:
            outcome="mandate_limit_reached"
        elif cap<data.requested_minor and not data.partial_amount_allowed:
            outcome="amount_change_requires_permission"
        else:
            amount=cap
            outcome="offline_plan_prepared"
    canonical=json.dumps({"schema":1,"merchant_id":merchant_id,"application_id":application_id,
        "as_of":today.isoformat(),"snapshot":data.model_dump(mode="json")},sort_keys=True,separators=(",",":"))
    return {"schema_version":1,"source":"caller_supplied_synthetic_snapshot","currency":"LSL",
        "snapshot_version":data.snapshot_version,"as_of":today.isoformat(),
        "outcome":outcome,"planned_minor":amount,
        "snapshot_fingerprint":hashlib.sha256(canonical.encode()).hexdigest(),
        "balance_verified":False,"mandate_verified":False,"idempotency_reserved":False,
        "provider_certified":False,"dispatch_enabled":False,"posting_enabled":False,
        "retry_authorized":False,"execution_authorized":False}
