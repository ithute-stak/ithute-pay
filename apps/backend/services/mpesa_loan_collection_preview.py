"""Offline company M-PESA direct-debit batch preview. No dispatch, reservation or posting."""
from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from database.models.collection import LenderRepaymentSnapshot, LoanRepaymentHold

from database.models import Application, Mandate, MandateCharge, PaymentCustomer
from database.schemas.collections import LoanRepaymentPreview
from services.collection_contract import preview_loan_repayment
from services.collection_drafts import _scope
from services.lender_repayment_snapshots import latest_snapshot
from services.mpesa_direct_b2b_preview import _company_profile, _profile_checks
from services.mpesa_pass_through_lifecycle import TransactionError
from services.mpesa_pass_through_readiness import check_account_readiness


class BatchItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    loan_reference: UUID
    mandate_id: UUID
    expected_snapshot_version: int = Field(gt=0, le=2147483647, strict=True)
    expected_snapshot_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    requested_minor: int = Field(gt=0, le=9999999999, strict=True)


class BatchPreview(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    items: list[BatchItem] = Field(min_length=1, max_length=50)
    confirm_synthetic_only: Literal[True]

    @model_validator(mode="after")
    def unique_items(self):
        for field in ("loan_reference", "mandate_id"):
            ids = [getattr(item, field) for item in self.items]
            if any(v.int == 0 for v in ids) or len(set(ids)) != len(ids):
                raise ValueError("Nonzero unique loan and mandate identifiers required")
        return self


def _fixture_terms(mandate, snapshot, profile, shortcode, today):
    """Accept only explicitly bound synthetic fixture terms, never ordinary mandates."""
    metadata = mandate.metadata_json
    fixture = metadata.get("synthetic_loan_collection") if isinstance(metadata, dict) else None
    if not isinstance(fixture, dict) or fixture.get("synthetic_only") is not True:
        return None
    expected = dict(customer_id=snapshot["customer_id"], loan_reference=snapshot["loan_reference"],
                    profile_id=profile.id, profile_revision=profile.updated_at.isoformat(),
                    shortcode=shortcode)
    if any(fixture.get(k) != v for k, v in expected.items()):
        return None
    if fixture.get("source") == "server_fixture_v1":
        if (mandate.status != "offline_fixture" or not mandate.public_id.startswith("mpesa_fixture_")
                or mandate.provider_mandate_id is not None or mandate.msisdn_token is not None
                or mandate.customer_phone != "SYNTHETIC_ONLY"):
            return None
    elif mandate.status != "active" or not mandate.provider_mandate_id:
        return None
    try:
        first = date.fromisoformat(mandate.first_payment_date or "")
        expiry = date.fromisoformat(mandate.expiry_date or "")
    except (ValueError, TypeError):
        return None
    if not first <= today <= expiry:
        return None
    if mandate.frequency == "once":
        if today != first:
            return None
    elif mandate.frequency == "monthly":
        start, end = mandate.payment_day_from, mandate.payment_day_to
        if type(start) is not int or type(end) is not int or not 1 <= start <= today.day <= end <= 31:
            return None
    else:
        return None
    maximum, remaining = fixture.get("maximum_minor"), fixture.get("remaining_minor")
    partial = fixture.get("partial_amount_allowed")
    if (type(maximum) is not int or type(remaining) is not int or type(partial) is not bool
            or not 0 <= remaining <= 9999999999 or not 1 <= maximum <= 9999999999):
        return None
    return maximum, remaining, partial


def _company_context(db, *, merchant_id, application_id):
    if db.scalar(_scope(merchant_id, application_id)) is None:
        raise ValueError("Test application unavailable")
    app = db.get(Application, application_id)
    try:
        readiness = check_account_readiness(db, merchant_id=merchant_id, environment="sandbox")
        profile = _company_profile(db, app, "sandbox")
    except TransactionError as exc:
        raise ValueError("Company configuration unavailable") from exc
    blockers = []
    shortcode = _profile_checks(profile, "sandbox", "company", blockers)
    metadata = profile.metadata_json if profile else None
    caps = metadata.get("capabilities") if isinstance(metadata, dict) else None
    if (blockers or shortcode != readiness.funding_shortcode or not profile
            or profile.application_id != application_id or not isinstance(caps, dict)
            or caps.get("direct_debit") is not True):
        raise ValueError("Reviewed company application direct-debit configuration required")

    return profile, shortcode


def _loan_conflict(db, *, application_id, merchant_id, mandate, snapshot):
    # Conservative cross-rail protection. A local hold or duplicate identity
    # requires review, even if the existing record is historical.
    hold = db.scalar(select(LoanRepaymentHold.id).where(
        LoanRepaymentHold.application_id == application_id,
        (LoanRepaymentHold.loan_reference == snapshot["loan_reference"]) |
        (LoanRepaymentHold.installment_reference == snapshot["installment_reference"])
    ).limit(1))
    if hold:
        return "existing_card_hold_review"
    duplicate = db.scalar(select(Mandate.id).where(
        Mandate.application_id == application_id, Mandate.merchant_id == merchant_id,
        Mandate.provider == "mpesa", Mandate.id != mandate.id,
        Mandate.metadata_json["synthetic_loan_collection"]["loan_reference"].as_string() == snapshot["loan_reference"]
    ).limit(1))
    if duplicate:
        return "duplicate_mandate_binding"
    other_installment = db.scalar(select(LenderRepaymentSnapshot.id).where(
        LenderRepaymentSnapshot.application_id == application_id,
        LenderRepaymentSnapshot.loan_reference != snapshot["loan_reference"],
        LenderRepaymentSnapshot.installment_reference == snapshot["installment_reference"]
    ).limit(1))
    if other_installment:
        return "duplicate_installment_binding"
    return None


def preview_batch(db, *, merchant_id, application_id, data, today):
    if type(data) is not BatchPreview or type(today) is not date:
        raise ValueError("Validated test batch required")
    data = BatchPreview.model_validate(data.model_dump())
    profile, shortcode = _company_context(db, merchant_id=merchant_id, application_id=application_id)

    results = []
    installments = set()
    for item in data.items:
        result = {"loan_reference": str(item.loan_reference), "outcome": "snapshot_unavailable", "planned_minor": 0}
        snapshot = latest_snapshot(db, merchant_id=merchant_id, application_id=application_id,
                                   loan_reference=str(item.loan_reference), today=today)
        if snapshot is None or not snapshot["current_business_date"] or (
                snapshot["version"], snapshot["fingerprint"]) != (
                item.expected_snapshot_version, item.expected_snapshot_fingerprint):
            results.append(result)
            continue
        installment = snapshot["installment_reference"]
        if installment in installments:
            raise ValueError("Duplicate installment in batch")
        installments.add(installment)
        customer = db.scalar(select(PaymentCustomer.id).where(
            PaymentCustomer.id == snapshot["customer_id"], PaymentCustomer.application_id == application_id,
            PaymentCustomer.state == "active"))
        mandate = db.scalar(select(Mandate).where(
            Mandate.id == str(item.mandate_id), Mandate.merchant_id == merchant_id,
            Mandate.application_id == application_id, Mandate.provider == "mpesa"))
        terms = _fixture_terms(mandate, snapshot, profile, shortcode, today) if mandate and customer else None
        if terms is None:
            result["outcome"] = "mandate_unavailable"
            results.append(result)
            continue
        conflict = _loan_conflict(db, application_id=application_id, merchant_id=merchant_id,
                                  mandate=mandate, snapshot=snapshot)
        if conflict:
            result["outcome"] = conflict
            results.append(result)
            continue
        # Even a failed historical charge blocks this preview: this API cannot
        # reconcile provider evidence or prove the remaining mandate allowance.
        prior = db.scalar(select(MandateCharge.id).where(
            MandateCharge.mandate_id == mandate.id).limit(1))
        maximum, remaining, partial = terms
        contract = LoanRepaymentPreview(
            loan_reference=snapshot["loan_reference"], installment_reference=installment,
            snapshot_version=snapshot["version"], outstanding_minor=snapshot["outstanding_minor"],
            installment_remaining_minor=snapshot["installment_remaining_minor"],
            requested_minor=item.requested_minor, mandate_maximum_minor=maximum,
            mandate_remaining_minor=remaining, partial_amount_allowed=partial,
            prior_attempt="unknown" if prior else "none", mandate_state="active",
            due_on=snapshot["due_on"], confirm_synthetic_only=True)
        planned = preview_loan_repayment(contract, merchant_id=merchant_id,
                                         application_id=application_id, today=today)
        result.update(outcome=planned["outcome"], planned_minor=planned["planned_minor"])
        results.append(result)
    return {"source": "offline_company_mandate_fixture_preview", "currency": "LSL",
            "as_of": today.isoformat(), "items": results,
            "planned_total_minor": sum(row["planned_minor"] for row in results),
            "ready_count": sum(row["outcome"] == "offline_plan_prepared" for row in results),
            "provider_certified": False, "mandate_verified": False, "balance_verified": False,
            "retry_authorized": False, "dispatch_enabled": False, "posting_enabled": False,
            "execution_authorized": False, "idempotency_reserved": False}
