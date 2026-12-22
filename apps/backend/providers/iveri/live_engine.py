"""Production card collection planning and evidence review, without dispatch.

Only a production vault snapshot can create a plan. References are derived
from the original iPay payment identity, never a browser-supplied gateway ID.
No transport, token resolution, automatic retries or financial posting.
"""
from dataclasses import dataclass, field
from decimal import Decimal
import hashlib
import json
import re
from uuid import UUID

from .cards import minor_units
from .contracts import decode_response


def _uuid(value):
    parsed = UUID(str(value))
    if not parsed.int:
        raise ValueError("Invalid payment identity")
    return parsed


@dataclass(frozen=True)
class CollectionPlan:
    merchant_id: UUID
    application_id: UUID
    payment_id: UUID
    profile_version: int
    provider_application: UUID = field(repr=False)
    amount_minor: int
    reference: str
    trace: str
    fingerprint: str = field(repr=False)

    def blockers(self):
        # Independent future controls. A prepared plan never grants permission.
        return ("acquirer_activation", "live_token_and_consent",
                "verified_3ds", "durable_dispatch_claim", "financial_release")


def _plan(*, merchant_id, application_id, payment_id, version, profile, amount):
    merchant, app, payment = map(_uuid, (merchant_id, application_id, payment_id))
    provider_app = _uuid(profile.provider_application_id)
    units = int(minor_units(amount))
    if (profile.currency != "LSL" or "collections" not in profile.products
            or type(profile.max_amount_minor) is not int or units > profile.max_amount_minor
            or type(version) is not int or version < 1):
        raise ValueError("Production collection policy or limit unavailable")
    identity = f"ipay/iveri/production/{merchant}/{app}/{payment}"
    reference = "ip-" + hashlib.sha256(identity.encode()).hexdigest()[:40]
    trace = "ct-" + hashlib.sha256(("trace/" + identity).encode()).hexdigest()[:40]
    terms = [identity, str(provider_app), version, "LSL", units, "Debit"]
    fingerprint = hashlib.sha256(json.dumps(terms, separators=(",", ":")).encode()).hexdigest()
    return CollectionPlan(merchant, app, payment, version, provider_app, units,
                          reference, trace, fingerprint)


def prepare_collection(db, *, merchant_id, application_id, payment_id, expected_version, amount: Decimal):
    """Caller owns transaction. Lock active merchant, live application and profile."""
    from . import environment_profiles as profiles
    mid, aid = str(_uuid(merchant_id)), str(_uuid(application_id))
    row = profiles.scope(db, mid, aid, "production")
    if (row is None or row.environment != "production" or row.state != "staged"
            or type(expected_version) is not int or row.version != expected_version):
        raise ValueError("Current production profile required")
    profile = profiles._decode(row, mid)
    return _plan(merchant_id=mid, application_id=aid, payment_id=payment_id,
                 version=row.version, profile=profile, amount=amount)


def require_same_intent(original: CollectionPlan, candidate: CollectionPlan):
    """Compare against the original trusted plan before considering a replay."""
    if type(original) is not CollectionPlan or type(candidate) is not CollectionPlan or original != candidate:
        raise ValueError("Payment terms changed")


@dataclass(frozen=True)
class Observation:
    outcome: str
    code: str | None = None
    request_id: UUID | None = field(default=None, repr=False)
    intent: str | None = field(default=None, repr=False)
    retry_authorized: bool = field(default=False, init=False)
    posting_enabled: bool = field(default=False, init=False)


def review(plan: CollectionPlan, *, raw: bytes, http_status: int,
           original: Observation | None = None) -> Observation:
    """Correlate a debit or subsequent TransactionStatus, never trust HTTP alone."""
    unknown = Observation("manual_review")
    if type(plan) is not CollectionPlan or type(raw) is not bytes or http_status != 200:
        return unknown
    try:
        payload = decode_response(raw, operation="Transaction" if original is None else "Enquiry")
        if payload["Version"] != "2.0" or payload["Direction"] != "Response":
            return unknown
        if original is None:
            tx = payload["Transaction"]
        else:
            if type(original) is not Observation or original.request_id is None or original.intent != plan.fingerprint:
                return unknown
            enquiry = payload["Enquiry"]
            if (enquiry["Command"] != "TransactionStatus" or enquiry["Mode"].lower() != "live"
                    or _uuid(enquiry["ApplicationID"]) != plan.provider_application
                    or enquiry["OriginalMerchantReference"] != plan.reference):
                return unknown
            tx = enquiry["TransactionStatus"]
        if (tx["Command"] != "Debit" or tx["Mode"].lower() != "live"
                or _uuid(tx["ApplicationID"]) != plan.provider_application
                or tx["MerchantReference"] != plan.reference or tx["MerchantTrace"] != plan.trace
                or tx["Currency"] != "LSL" or tx["Amount"] != str(plan.amount_minor)
                or "MerchantSubID" in tx):
            return unknown
        request_id = _uuid(tx["RequestID"])
        result = tx["Result"]
        status, code = result["Status"], result["Code"]
        if not re.fullmatch(r"[0-9]{1,3}", code) or status not in ("0", "-1", "1"):
            return unknown
        if original is not None:
            if request_id != original.request_id:
                return unknown
            if original.outcome == "reported_approval" and original.code == code == "0" and status == "0":
                return Observation("matching_reports_pending_settlement", code, request_id, plan.fingerprint)
            return Observation("reconciliation_required", code, request_id, plan.fingerprint)
        if status == code == "0":
            return Observation("reported_approval", code, request_id, plan.fingerprint)
        return Observation("reconciliation_required", code, request_id, plan.fingerprint)
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError):
        return unknown
