"""Synthetic authorization evidence; no cardholder, acquirer or payment authority."""
import hashlib
import json
from datetime import date
from sqlalchemy import select
from database.models import CardConsent, PaymentToken, PaymentCustomer
from database.models.card_consent import SandboxAuthorizationEvidence
from . import iveri_sandbox_mandates as mandates
from . import iveri_sandbox_tokens as vault
from . import iveri_sandbox_installments as installments


def _digest(row, *, merchant_id,application_id,profile_version,recorded_on,partial_amount_allowed):
    terms={"purpose":"synthetic_authorization_v1","merchant_id":merchant_id,
        "application_id":application_id,"consent_id":row.id,"token_id":row.token_id,
        "mandate_version":row.version,"profile_version":profile_version,
        "token_version":row.token_version,"credential_revision":row.credential_revision,
        "mandate_terms_sha256":row.evidence_sha256,"currency":row.currency,
        "maximum_minor":row.maximum_minor,"starts_on":row.starts_on.isoformat(),
        "ends_on":row.ends_on.isoformat(),"frequency":row.frequency,
        "recorded_on":recorded_on.isoformat(),"partial_amount_allowed":partial_amount_allowed}
    return hashlib.sha256(json.dumps(terms,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def _payload(row,evidence,today):
    return {"mandate_id":row.id,"mandate_version":evidence.mandate_version,
        "profile_version":evidence.profile_version,"recorded_on":evidence.recorded_on.isoformat(),
        "maximum_minor":row.maximum_minor,"currency":"LSL","starts_on":row.starts_on.isoformat(),
        "ends_on":row.ends_on.isoformat(),"frequency":row.frequency,
        "partial_amount_allowed":evidence.partial_amount_allowed,"terms_sha256":evidence.terms_sha256,
        "state":"revoked" if row.state=="revoked" else "expired" if row.ends_on<today else "recorded_synthetic",
        "source":"synthetic_operator_terms","consent_verified":False,"provider_certified":False,
        "execution_authorized":False,"dispatch_enabled":False,"posting_enabled":False}


def record(db, *, merchant_id,application_id,mandate_id,expected_profile_version,
           expected_mandate_version,partial_amount_allowed,confirm_synthetic_only,today):
    if (confirm_synthetic_only is not True or type(partial_amount_allowed) is not bool
            or type(today) is not date):
        raise ValueError("Explicit synthetic terms required")
    row,secret,_=installments._mandate(db,merchant_id=merchant_id,application_id=application_id,
        mandate_id=mandate_id,expected_profile_version=expected_profile_version,
        expected_mandate_version=expected_mandate_version,today=today)
    vault._validate_token(secret,row.ends_on)
    existing=db.get(SandboxAuthorizationEvidence,row.id)
    if existing is not None:
        expected=_digest(row,merchant_id=merchant_id,application_id=application_id,
            profile_version=expected_profile_version,recorded_on=existing.recorded_on,
            partial_amount_allowed=partial_amount_allowed)
        if (existing.terms_sha256!=expected or existing.mandate_version!=row.version
                or existing.profile_version!=expected_profile_version
                or existing.partial_amount_allowed!=partial_amount_allowed):
            raise ValueError("Conflicting authorization terms; new mandate required")
        return _payload(row,existing,today)
    evidence=SandboxAuthorizationEvidence(consent_id=row.id,mandate_version=row.version,
        profile_version=expected_profile_version,recorded_on=today,partial_amount_allowed=partial_amount_allowed,
        terms_sha256=_digest(row,merchant_id=merchant_id,application_id=application_id,
            profile_version=expected_profile_version,recorded_on=today,partial_amount_allowed=partial_amount_allowed))
    db.add(evidence);db.flush()
    return _payload(row,evidence,today)


def history(db, *, application_id,mandate_id,today):
    # Caller establishes platform administrator and merchant/application scope.
    row=db.scalar(select(CardConsent).join(PaymentToken,PaymentToken.id==CardConsent.token_id)
        .join(PaymentCustomer,PaymentCustomer.id==PaymentToken.customer_id).where(
        CardConsent.id==mandate_id,CardConsent.state.in_((mandates.STATE,"revoked")),
        PaymentToken.application_id==application_id,PaymentCustomer.application_id==application_id,
        PaymentCustomer.external_reference==vault.FIXTURE_CUSTOMER,
        PaymentCustomer.idempotency_key==vault.FIXTURE_CUSTOMER,
        PaymentToken.state.in_((vault.STATE,"revoked"))))
    evidence=db.get(SandboxAuthorizationEvidence,mandate_id) if row is not None else None
    return _payload(row,evidence,today) if evidence is not None else None


def preview(db, *, merchant_id,application_id,mandate_id,installment_id,
            expected_profile_version,expected_mandate_version,expected_version,
            expected_terms_sha256,loan_reference,expected_snapshot_version,
            expected_snapshot_fingerprint,requested_minor,confirm_synthetic_only,today):
    if confirm_synthetic_only is not True:
        raise ValueError("Explicit synthetic test required")
    row,_,_=installments._mandate(db,merchant_id=merchant_id,application_id=application_id,
        mandate_id=mandate_id,expected_profile_version=expected_profile_version,
        expected_mandate_version=expected_mandate_version,today=today)
    evidence=db.get(SandboxAuthorizationEvidence,row.id)
    if (evidence is None or evidence.mandate_version!=row.version
            or evidence.profile_version!=expected_profile_version or evidence.recorded_on>today
            or evidence.terms_sha256!=expected_terms_sha256
            or evidence.terms_sha256!=_digest(row,merchant_id=merchant_id,application_id=application_id,
                profile_version=expected_profile_version,recorded_on=evidence.recorded_on,
                partial_amount_allowed=evidence.partial_amount_allowed)):
        raise ValueError("Current exact synthetic authorization evidence required")
    result=installments.preview_stored_repayment(db,merchant_id=merchant_id,application_id=application_id,
        mandate_id=mandate_id,installment_id=installment_id,expected_profile_version=expected_profile_version,
        expected_mandate_version=expected_mandate_version,expected_version=expected_version,today=today,
        loan_reference=loan_reference,expected_snapshot_version=expected_snapshot_version,
        expected_snapshot_fingerprint=expected_snapshot_fingerprint,requested_minor=requested_minor,
        assume_partial_permission=evidence.partial_amount_allowed,confirm_synthetic_only=True)
    result.pop("assumed_partial_permission")
    return {**result,"authorization_source":"recorded_synthetic_terms",
        "authorization_terms_sha256":evidence.terms_sha256,"recorded_partial_permission":evidence.partial_amount_allowed,
        "consent_verified":False,"partial_permission_verified":False}
