"""Record provider reference metadata only; never contact a provider or change payment permissions."""
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import case, func, literal, or_, select

from database.models import ProviderConfiguration
from database.models.mpesa_certification import MpesaCertificationEvidence as Evidence, MpesaCertificationReview as Review
from integrations.mpesa.contracts import MPESA_CAPABILITY_KEYS


class EvidenceSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_key: UUID
    expected_profile_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    product: Literal["collection", "reversal", "query", "payout", "transfer", "authorization", "direct_debit"]
    category: Literal["credentials", "product_permission", "certification_result", "operational_restrictions"]
    provider_reference: str = Field(min_length=3, max_length=100, pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
    restrictions_reference: str | None = Field(default=None, min_length=3, max_length=100, pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
    issued_on: date
    expires_on: date | None = None
    confirm_reference_only: Literal[True]

    @model_validator(mode="after")
    def validate_reference(self):
        if self.expires_on is not None and self.expires_on < self.issued_on:
            raise ValueError("Expiry precedes issue date")
        for reference in (self.provider_reference, self.restrictions_reference):
            if reference and ("://" in reference or reference.startswith(("ipb_", "sk_", "eyJ")) or reference.isdigit()):
                raise ValueError("Only non-secret document references are allowed")
        return self


class EvidenceDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0, le=1, strict=True)
    decision: Literal["accepted_for_local_review", "rejected", "revoked", "superseded"]
    reason: Literal["reference_checked", "reference_invalid", "scope_mismatch", "expired", "provider_withdrawn", "replaced", "other"]
    confirm_local_review_only: Literal[True]


def business_date():
    return datetime.now(ZoneInfo("Africa/Maseru")).date()


def _hash(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


def _profile(db, app, environment, *, lock=False):
    base = select(ProviderConfiguration).where(
        ProviderConfiguration.merchant_id == app.merchant_id, ProviderConfiguration.provider == "mpesa")
    exact = base.where(ProviderConfiguration.application_id == app.id)
    rows = db.scalars(exact.with_for_update() if lock else exact).all()
    inherited = db.scalars(base.where(ProviderConfiguration.application_id.is_(None),
        ProviderConfiguration.environment == environment, ProviderConfiguration.enabled.is_(True))).first()
    if len(rows) != 1 or inherited is not None or rows[0].environment != environment:
        return None, None
    row = rows[0]
    if not row.updated_at:
        return None, None
    stamp = row.updated_at
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    identity = [row.id, stamp.astimezone(timezone.utc).isoformat(), row.merchant_id, row.application_id, environment]
    # Public revision is derived solely from non-secret identity/time. Internal
    # binding also detects configuration/credential changes without decrypting.
    binding = _hash(identity + [row.mode, row.enabled, row.market, row.country, row.currency,
        row.service_provider_code, row.origin, row.api_key_ciphertext, row.public_key, row.metadata_json])
    return _hash(identity), binding


def _scope(app, environment):
    return select(Evidence).where(Evidence.merchant_id == app.merchant_id,
        Evidence.application_id == app.id, Evidence.environment == environment)


def _history(db, row):
    return db.scalars(select(Review).where(Review.evidence_id == row.id).order_by(Review.revision)).all()


def _utc_iso(value):
    # SQLite drops timezone information when reloading an aware datetime.
    # Normalize both newly flushed and persisted values to the same UTC form.
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _payload(row, history, binding, today, *, show_actors=False):
    expired = row.expires_on is not None and row.expires_on < today
    stale = binding is None or row.profile_binding != binding
    current = history[-1].decision if history else "submitted"
    return {"id": row.id, "product": row.product, "category": row.category,
        "issuer": "Vodacom (reported, not independently verified)", "permitted_scope": "selected_application_product_only",
        "provider_reference": row.provider_reference, "restrictions_reference": row.restrictions_reference,
        "issued_on": row.issued_on.isoformat(), "expires_on": row.expires_on.isoformat() if row.expires_on else None,
        "submitted_at": _utc_iso(row.submitted_at), "revision": len(history), "status": current,
        "expired": expired, "profile_changed": stale,
        "current_local_review": current == "accepted_for_local_review" and not expired and not stale,
        "history": [{"revision": e.revision, "decision": e.decision, "reason": e.reason,
            "reviewed_at": _utc_iso(e.reviewed_at), **({"reviewed_by": e.reviewed_by} if show_actors else {})} for e in history],
        **({"submitted_by": row.submitted_by} if show_actors else {}),
        "provider_authorized": False, "execution_authorized": False, "dispatch_enabled": False}


def list_evidence(db, *, app, environment, limit, after, show_actors=False):
    revision, binding = _profile(db, app, environment)
    query = _scope(app, environment).order_by(Evidence.id).limit(limit + 1)
    if after:
        query = query.where(Evidence.id > str(after))
    rows = db.scalars(query).all()
    today = business_date()
    return {"source": "local_mpesa_certification_evidence", "merchant_id": app.merchant_id,
        "application_id": app.id, "environment": environment, "profile_revision": revision,
        "items": [_payload(row, _history(db, row), binding, today, show_actors=show_actors) for row in rows[:limit]],
        "next_cursor": rows[limit-1].id if len(rows) > limit else None,
        "provider_authorized": False, "execution_authorized": False, "dispatch_enabled": False}


def submit_evidence(db, *, app, environment, actor_id, data):
    revision, binding = _profile(db, app, environment, lock=True)
    today = business_date()
    if binding is None or revision != data.expected_profile_revision or data.issued_on > today:
        raise ValueError("Exact current profile and valid issue date required")
    if data.product not in MPESA_CAPABILITY_KEYS:
        raise ValueError("Unsupported product")
    fields = {key: getattr(data, key) for key in ("product", "category", "provider_reference",
        "restrictions_reference", "issued_on", "expires_on")}
    query = _scope(app, environment)
    existing = db.scalar(query.where(Evidence.request_key == str(data.request_key)))
    if existing is None:
        existing = db.scalar(query.where(Evidence.profile_binding == binding, Evidence.product == data.product,
            Evidence.category == data.category, Evidence.provider_reference == data.provider_reference))
    if existing is not None:
        if (existing.profile_binding != binding or
                any(getattr(existing, key) != value for key, value in fields.items())):
            raise ValueError("Conflicting certification reference or request key")
        # Different key with identical immutable reference is the same evidence;
        # don't consume or reserve another key.
        if existing.request_key != str(data.request_key):
            raise ValueError("Reference already submitted; refresh the list")
        return _payload(existing, _history(db, existing), binding, today), False
    row = Evidence(merchant_id=app.merchant_id, application_id=app.id,
        environment=environment, profile_binding=binding, request_key=str(data.request_key),
        submitted_by=actor_id, **fields)
    db.add(row)
    db.flush()
    return _payload(row, [], binding, today), True


def review_evidence(db, *, app, environment, actor_id, evidence_id, data):
    _, binding = _profile(db, app, environment, lock=True)
    row = db.scalar(_scope(app, environment).where(Evidence.id == str(evidence_id)).with_for_update())
    if row is None:
        return None
    history = _history(db, row)
    today = business_date()
    if row.submitted_by == actor_id or len(history) != data.expected_revision:
        raise ValueError("Independent reviewer and current evidence revision required")
    if not history:
        allowed = data.decision in ("accepted_for_local_review", "rejected")
    else:
        allowed = len(history) == 1 and history[0].decision == "accepted_for_local_review" and data.decision in ("revoked", "superseded")
    if not allowed:
        raise ValueError("Invalid review transition")
    current = _payload(row, history, binding, today, show_actors=True)
    if data.decision == "accepted_for_local_review" and (current["expired"] or current["profile_changed"] or data.reason != "reference_checked"):
        raise ValueError("Cannot accept stale, expired or unchecked evidence")
    if data.decision != "accepted_for_local_review" and data.reason == "reference_checked":
        raise ValueError("Adverse decision requires a reason")
    event = Review(evidence_id=row.id, revision=len(history)+1, decision=data.decision,
        reason=data.reason, reviewed_by=actor_id)
    db.add(event)
    db.flush()
    return _payload(row, history+[event], binding, today, show_actors=True)


CERTIFICATION_CATEGORIES = ("credentials", "product_permission", "certification_result", "operational_restrictions")


def certification_summary(db, *, app, environment):
    """Bounded metadata-only aggregate of the whole exact scope, independent of pagination.

    A current review is a local documentary milestone, never provider authorization.
    Stale/expired records take precedence over their historical review status.
    """
    revision, binding = _profile(db, app, environment)
    today = business_date()
    latest = (select(Review.decision).where(Review.evidence_id == Evidence.id)
        .order_by(Review.revision.desc()).limit(1).correlate(Evidence).scalar_subquery())
    stale = literal(True) if binding is None else or_(
        Evidence.profile_binding != binding, Evidence.issued_on > today, Evidence.expires_on < today)
    state = case(
        (stale, "stale"),
        (latest == "accepted_for_local_review", "current"),
        (latest.is_(None), "pending"),
        else_="adverse",
    )
    counts = {(product, category): dict(current=0, pending=0, stale=0, adverse=0)
        for product in MPESA_CAPABILITY_KEYS for category in CERTIFICATION_CATEGORIES}
    scoped = select(Evidence.product, Evidence.category, state.label("review_state")).where(
        Evidence.merchant_id == app.merchant_id, Evidence.application_id == app.id,
        Evidence.environment == environment).subquery()
    rows = db.execute(select(scoped.c.product, scoped.c.category, scoped.c.review_state, func.count())
        .group_by(scoped.c.product, scoped.c.category, scoped.c.review_state)).all()
    for product, category, status, count in rows:
        counts[(product, category)][status] = count
    return {
        "as_of": today.isoformat(), "profile_bound": revision is not None,
        "products": [{"product": product, "categories": [
            {"category": category, **counts[(product, category)]}
            for category in CERTIFICATION_CATEGORIES]} for product in MPESA_CAPABILITY_KEYS],
        "provider_authorized": False, "execution_authorized": False, "dispatch_enabled": False,
    }
