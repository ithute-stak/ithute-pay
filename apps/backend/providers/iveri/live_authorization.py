"""Phase 2: live identity checks, local Legacy enquiry preparation and payment review.

No card inputs or transport. No claim, bank authorization or dispatch is issued here.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal, localcontext
import hashlib
import json
from uuid import UUID

from .contracts import NEDBANK_PORTAL, TRANSACTION_PATH
from .live_engine import CollectionPlan, Observation, _plan, _uuid, require_same_intent


def _check_identity(settings, mid, aid, profile):
    """Match a server-owned scope pin independent of the encrypted vault."""
    pins = settings.IVERI_LIVE_PROFILE_PINS
    key = f"{_uuid(mid)}/{_uuid(aid)}"
    entry = pins.get(key)
    if not isinstance(entry, dict) or set(entry) != {"application_id", "certificate_id"}:
        raise ValueError("Missing live identity pin")
    provider = _uuid(profile.provider_application_id)
    if (provider != _uuid(entry["application_id"]) or
            _uuid(profile.certificate_id) != _uuid(entry["certificate_id"]) or
            any(k != key and _uuid(v["application_id"]) == provider for k, v in pins.items())):
        raise ValueError("Live credential scope mismatch")
    sandbox = settings.IVERI_SANDBOX_TEST_APPLICATION_ID
    if sandbox and provider == _uuid(sandbox):
        raise ValueError("Test application is never a live identity")
    if profile.authentication != "legacy" or profile.digest_secret is not None:
        raise ValueError("Legacy profile required. No authentication fallback")


def _snapshot(row, mid, aid):
    from database.config.config import settings
    from . import environment_profiles as profiles
    from .credential_binding import credential_revision
    if (row is None or row.environment != "production" or row.state != "staged"
            or _uuid(row.application_id) != _uuid(aid)):
        raise ValueError("Production profile required")
    profile = profiles._decode(row, str(_uuid(mid)))
    _check_identity(settings, mid, aid, profile)
    return profile, credential_revision(row.ciphertext)


def local_controls(row, mid, aid):
    """Display only fixed check labels. Profile values stay on the server."""
    checks = {"live_identity": "blocked", "collection_policy": "blocked"}
    try:
        profile, _ = _snapshot(row, mid, aid)
        checks["live_identity"] = "pass"
        if (profile.currency == "LSL" and "collections" in profile.products
                and type(profile.max_amount_minor) is int and profile.max_amount_minor > 0):
            checks["collection_policy"] = "pass"
    except (ValueError, TypeError, AttributeError, KeyError, LookupError):
        pass
    return checks


def _current(db, plan):
    from . import environment_profiles as profiles
    if type(plan) is not CollectionPlan or type(plan.amount_minor) is not int:
        raise ValueError("Original intent required")
    mid, aid = str(plan.merchant_id), str(plan.application_id)
    row = profiles.scope(db, mid, aid, "production")
    profile, revision = _snapshot(row, mid, aid)
    with localcontext() as ctx:
        ctx.prec = 32
        amount = Decimal(plan.amount_minor).scaleb(-2)
    require_same_intent(plan, _plan(merchant_id=mid, application_id=aid, payment_id=plan.payment_id,
        version=row.version, profile=profile, amount=amount))
    return profile, revision


@dataclass(frozen=True)
class EnquiryPreview:
    endpoint: str
    body_sha256: str = field(repr=False)
    credential_revision: str = field(repr=False)
    authentication_verified: bool = field(default=False, init=False)
    network_sent: bool = field(default=False, init=False)


def _legacy_body(plan, profile):
    def guid(value):
        return "{" + str(_uuid(value)).upper() + "}"
    packet = {"Version": "2.0", "ProductType": "Enterprise", "Direction": "Request",
              "CertificateID": guid(profile.certificate_id),
              "Enquiry": {"Command": "TransactionStatus", "Mode": "Live",
                          "ApplicationID": guid(profile.provider_application_id),
                          "OriginalMerchantReference": plan.reference}}
    return json.dumps(packet, separators=(",", ":")).encode("ascii")


def prepare_authentication(db, plan, original):
    """Rehearse a read-only status enquiry for a prior correlated debit only."""
    profile, revision = _current(db, plan)
    if (type(original) is not Observation or original.intent != plan.fingerprint
            or type(original.request_id) is not UUID or not original.request_id.int
            or original.outcome not in {"reported_approval", "reconciliation_required"}):
        raise ValueError("Original observation required")
    fingerprint = hashlib.sha256(_legacy_body(plan, profile)).hexdigest()
    return EnquiryPreview(NEDBANK_PORTAL + TRANSACTION_PATH, fingerprint, revision)


@dataclass(frozen=True)
class ReviewEvidence:
    """Internal evidence references only. Never construct from HTTP parameters."""
    intent: str
    credential_revision: str = field(repr=False)
    operator: UUID
    reviewer: UUID
    token_record: UUID = field(repr=False)
    consent_record: UUID = field(repr=False)
    authentication_record: UUID = field(repr=False)
    issued_at: datetime
    expires_at: datetime
    environment: str


@dataclass(frozen=True)
class AuthorizationReview:
    blockers: tuple[str, ...]
    payment_authorized: bool = field(default=False, init=False)
    dispatch_enabled: bool = field(default=False, init=False)
    posting_enabled: bool = field(default=False, init=False)


def review_authorization(db, plan, evidence, *, now):
    """Validate local bindings only. Missing authoritative proofs remain blockers."""
    _, revision = _current(db, plan)
    if type(evidence) is not ReviewEvidence or evidence.environment != "production":
        raise ValueError("Production review required")
    if evidence.intent != plan.fingerprint or evidence.credential_revision != revision:
        raise ValueError("Stale or mismatched evidence")
    ids = (evidence.operator, evidence.reviewer, evidence.token_record,
           evidence.consent_record, evidence.authentication_record)
    if any(type(v) is not UUID or not v.int for v in ids) or len(set(ids)) != len(ids):
        raise ValueError("Independent review and distinct evidence required")
    if (any(type(t) is not datetime or t.utcoffset() is None
            for t in (now, evidence.issued_at, evidence.expires_at))
            or not evidence.issued_at <= now < evidence.expires_at
            or evidence.expires_at - evidence.issued_at > timedelta(minutes=5)):
        raise ValueError("Invalid review window")
    return AuthorizationReview((*plan.blockers(), "live_gateway_authentication",
                                "reviewer_entitlements", "single_use_evidence"))
