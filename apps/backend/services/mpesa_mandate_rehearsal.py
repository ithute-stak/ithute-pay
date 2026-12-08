"""Local-only registration of synthetic company collection authorisations."""
from datetime import date, timedelta
from hashlib import sha256
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from database.models import Application, Mandate, PaymentCustomer
from services.collection_drafts import _scope
from services.lender_repayment_snapshots import latest_snapshot
from services.mpesa_loan_collection_preview import _company_context, _fixture_terms

FIXTURE_KEY = "synthetic_loan_collection"
LOCAL_STATES = ("offline_fixture", "offline_revoked")


class FixtureRegistration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    loan_reference: UUID
    expected_snapshot_version: int = Field(gt=0, le=2147483647, strict=True)
    expected_snapshot_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    maximum_minor: int = Field(gt=0, le=9999999999, strict=True)
    total_limit_minor: int = Field(gt=0, le=9999999999, strict=True)
    partial_amount_allowed: bool = Field(strict=True)
    frequency: Literal["once", "monthly"]
    starts_on: date
    expires_on: date
    day_from: int | None = Field(default=None, ge=1, le=31, strict=True)
    day_to: int | None = Field(default=None, ge=1, le=31, strict=True)
    confirm_synthetic_only: Literal[True]

    @model_validator(mode="after")
    def valid_terms(self):
        if self.loan_reference.int == 0 or self.maximum_minor > self.total_limit_minor or self.starts_on > self.expires_on:
            raise ValueError("Invalid fixture terms")
        if self.frequency == "once":
            if self.starts_on != self.expires_on or self.day_from is not None or self.day_to is not None:
                raise ValueError("Invalid one-time terms")
        elif self.day_from is None or self.day_to is None or self.day_from > self.day_to:
            raise ValueError("Invalid monthly terms")
        return self


def _local_query(merchant_id, application_id):
    return select(Mandate).where(
        Mandate.merchant_id == merchant_id, Mandate.application_id == application_id,
        Mandate.provider == "mpesa", Mandate.status.in_(LOCAL_STATES),
        Mandate.public_id.startswith("mpesa_fixture_"),
        Mandate.provider_mandate_id.is_(None), Mandate.msisdn_token.is_(None),
        Mandate.customer_phone == "SYNTHETIC_ONLY",
        Mandate.metadata_json[FIXTURE_KEY]["source"].as_string() == "server_fixture_v1")


def _lock_scope(db, merchant_id, application_id):
    if db.scalar(_scope(merchant_id, application_id).with_for_update(of=Application)) is None:
        raise ValueError("Test application unavailable")


def payload(row):
    terms = row.metadata_json[FIXTURE_KEY]
    return {"mandate_id": row.id, "loan_reference": terms["loan_reference"],
            "status": row.status, "frequency": row.frequency,
            "starts_on": row.first_payment_date, "expires_on": row.expiry_date,
            "day_from": row.payment_day_from, "day_to": row.payment_day_to,
            "maximum_minor": terms["maximum_minor"], "total_limit_minor": terms["remaining_minor"],
            "partial_amount_allowed": terms["partial_amount_allowed"],
            "source": "offline_mandate_fixture", "currency": "LSL",
            "provider_certified": False, "mandate_verified": False,
            "dispatch_enabled": False, "posting_enabled": False,
            "execution_authorized": False}


def register_fixture(db, *, merchant_id, application_id, data, today):
    if type(data) is not FixtureRegistration or type(today) is not date:
        raise ValueError("Validated test registration required")
    data = FixtureRegistration.model_validate(data.model_dump())
    _lock_scope(db, merchant_id, application_id)
    loan = str(data.loan_reference)
    identity = sha256(f"{merchant_id}:{application_id}:{loan}".encode()).hexdigest()
    public_id = "mpesa_fixture_" + identity[:40]
    fingerprint = sha256(data.model_dump_json().encode()).hexdigest()
    existing = db.scalar(_local_query(merchant_id, application_id).where(Mandate.public_id == public_id))
    if existing is not None:
        if existing.metadata_json[FIXTURE_KEY].get("registration_fingerprint") != fingerprint:
            raise ValueError("Immutable fixture registration")
        return payload(existing)
    profile, shortcode = _company_context(db, merchant_id=merchant_id, application_id=application_id)
    snapshot = latest_snapshot(db, merchant_id=merchant_id, application_id=application_id,
                               loan_reference=loan, today=today)
    if (snapshot is None or not snapshot["current_business_date"] or
            (snapshot["version"], snapshot["fingerprint"]) !=
            (data.expected_snapshot_version, data.expected_snapshot_fingerprint) or
            data.total_limit_minor > snapshot["outstanding_minor"] or
            data.starts_on < today or data.expires_on > today + timedelta(days=366)):
        raise ValueError("Current snapshot and valid limits required")
    if db.scalar(select(PaymentCustomer.id).where(
            PaymentCustomer.id == snapshot["customer_id"], PaymentCustomer.application_id == application_id,
            PaymentCustomer.state == "active")) is None:
        raise ValueError("Active customer required")
    if db.scalar(select(Mandate.id).where(
            Mandate.application_id == application_id, Mandate.merchant_id == merchant_id,
            Mandate.metadata_json[FIXTURE_KEY]["loan_reference"].as_string() == loan).limit(1)):
        raise ValueError("Duplicate loan fixture")
    row = Mandate(public_id=public_id, application_id=application_id, merchant_id=merchant_id,
                  provider="mpesa", customer_phone="SYNTHETIC_ONLY", third_party_reference=identity[:32],
                  status="offline_fixture", frequency=data.frequency,
                  first_payment_date=data.starts_on.isoformat(), expiry_date=data.expires_on.isoformat(),
                  payment_day_from=data.day_from, payment_day_to=data.day_to,
                  metadata_json={FIXTURE_KEY: {
                      "source": "server_fixture_v1", "synthetic_only": True,
                      "customer_id": snapshot["customer_id"], "loan_reference": loan,
                      "profile_id": profile.id, "profile_revision": profile.updated_at.isoformat(),
                      "shortcode": shortcode, "maximum_minor": data.maximum_minor,
                      "remaining_minor": data.total_limit_minor,
                      "partial_amount_allowed": data.partial_amount_allowed,
                      "registration_fingerprint": fingerprint,
                      "snapshot_version": snapshot["version"], "snapshot_fingerprint": snapshot["fingerprint"]}})
    if _fixture_terms(row, snapshot, profile, shortcode, date.fromisoformat(snapshot["due_on"])) is None:
        raise ValueError("Terms do not cover installment due date")
    db.add(row)
    db.flush()
    return payload(row)


def list_fixtures(db, *, merchant_id, application_id, limit, after=None):
    if db.scalar(_scope(merchant_id, application_id)) is None:
        raise ValueError("Test application unavailable")
    query = _local_query(merchant_id, application_id)
    if after is not None:
        query = query.where(Mandate.id > str(after))
    rows = db.scalars(query.order_by(Mandate.id).limit(limit + 1)).all()
    return {"items": [payload(row) for row in rows[:limit]],
            "next_cursor": rows[limit - 1].id if len(rows) > limit else None}


def revoke_fixture(db, *, merchant_id, application_id, mandate_id):
    _lock_scope(db, merchant_id, application_id)
    row = db.scalar(_local_query(merchant_id, application_id).where(
        Mandate.id == str(mandate_id)).with_for_update())
    if row is None:
        return None
    row.status = "offline_revoked"
    db.flush()
    return payload(row)
