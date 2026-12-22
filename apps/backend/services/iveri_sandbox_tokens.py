"""Quarantined encrypted sandbox PANToken evidence in the existing token registry.

No HTTP route, provider dispatch or customer card enrollment is exposed here.
The caller owns its transaction and must supply the current profile snapshot
and evidence obtained from the approved test-only adapter. A stored token is
not proof of provider certification or a customer mandate.
"""
from datetime import date
import hashlib
import json
import secrets
from uuid import UUID
from sqlalchemy import select

from database.models import Application, PaymentCustomer, PaymentToken
from database.config.config import settings
from providers.iveri import environment_profiles as profiles
from providers.iveri.cards import CardToken
from providers.iveri.config import IVeriTestConfig
from providers.iveri.credential_binding import require_key, credential_revision, _unique_fields
from providers.iveri.tokenization import TokenizationEvidence, config_binding, _TEST_MASK
from services.crypto_service import encrypt_local_secret, decrypt_local_secret
from .payment_tokens import _customer

FIXTURE_CUSTOMER="iveri-sandbox-tokenization-fixture"
STATE="sandbox_test"


def _profile(db, merchant_id, application_id, expected_version, expected_revision):
    require_key()
    row=profiles.scope(db,merchant_id,application_id,"sandbox")
    if (row is None or row.state!="staged" or type(expected_version) is not int
            or row.version!=expected_version or credential_revision(row.ciphertext)!=expected_revision):
        raise ValueError("Current staged profile revision required")
    profile=profiles._decode(row,merchant_id)
    if profile.authentication!="legacy":
        raise ValueError("Legacy sandbox profile required")
    return IVeriTestConfig(str(profile.certificate_id),str(profile.provider_application_id))


def _fixture_customer(db, merchant_id, application_id, customer_id, *, active=True):
    if active:
        customer=_customer(db,merchant_id,application_id,customer_id)
    else:
        # Revocation remains possible after merchant/application/customer deactivation.
        customer=db.scalar(select(PaymentCustomer).join(Application,Application.id==PaymentCustomer.application_id)
            .where(PaymentCustomer.id==customer_id,PaymentCustomer.application_id==application_id,
                Application.merchant_id==merchant_id,Application.environment=="test")
            .with_for_update(of=PaymentCustomer).execution_options(populate_existing=True))
        if customer is None:
            raise ValueError("Unavailable scoped customer")
    if (customer.external_reference!=FIXTURE_CUSTOMER or customer.idempotency_key!=FIXTURE_CUSTOMER
            or (active and customer.state!="active")):
        raise ValueError("Dedicated synthetic sandbox customer required")
    return customer


def _identity(cfg, token):
    return hashlib.sha256((str(UUID(cfg.test_application_id))+":"+
                           str(UUID(token.transaction_index))).encode("ascii")).hexdigest()


def _validate_token(token, today):
    if (type(token) is not CardToken or token.masked_pan!=_TEST_MASK or type(today) is not date):
        raise ValueError("Documented test instrument required")
    expiry=(2000+int(token.expiry[2:]))*12+int(token.expiry[:2])
    if not today.year*12+today.month<=expiry<=today.year*12+today.month+120:
        raise ValueError("Invalid test token expiry")


def _decode(row,cfg,scope,today):
    try:
        data=json.loads(decrypt_local_secret(row.ciphertext),object_pairs_hook=_unique_fields)
        expected={"schema":1,"purpose":"iveri_sandbox_token_evidence",
                  **scope,"public_token":row.public_token,"revision":row.credential_revision,
                  "provider_app":str(UUID(cfg.test_application_id))}
        if set(data)!=set(expected)|{"index","masked_pan","expiry","request_id"} or any(data[k]!=v for k,v in expected.items()):
            raise ValueError("Scope mismatch")
        token=CardToken(data["index"],data["masked_pan"],data["expiry"])
        _validate_token(token,today)
        if _identity(cfg,token)!=row.provider_fingerprint or not UUID(data["request_id"]).int:
            raise ValueError("Identity mismatch")
        return token,str(UUID(data["request_id"]))
    except Exception:
        raise ValueError("Invalid or expired encrypted sandbox token") from None


def register_sandbox_token(db, *, merchant_id, application_id, customer_id,
                           expected_version, expected_revision, evidence, today,
                           confirm_test_retention):
    if (settings.IVERI_SANDBOX_TOKENIZATION_ENABLED is not True or confirm_test_retention is not True
            or type(evidence) is not TokenizationEvidence or evidence.outcome!="reported_test_token"
            or evidence.http_status!=200 or evidence.provider_code!="0"
            or any(v is not False for v in (evidence.provider_certified,evidence.payment_authorized,
                                              evidence.posting_enabled,evidence.live_enabled))):
        raise ValueError("Approved sandbox retention required")
    cfg=_profile(db,merchant_id,application_id,expected_version,expected_revision)
    _fixture_customer(db,merchant_id,application_id,customer_id)
    if evidence.config_binding!=config_binding(cfg):
        raise ValueError("Token evidence application mismatch")
    token=evidence.token
    _validate_token(token,today)
    try:
        request_id=str(UUID(evidence.request_id))
        if not UUID(request_id).int:
            raise ValueError("Zero request identifier")
    except (TypeError,ValueError,AttributeError):
        raise ValueError("Invalid test token evidence") from None
    scope=dict(merchant_id=merchant_id,application_id=application_id,customer_id=customer_id)
    fingerprint=_identity(cfg,token)
    row=db.scalar(select(PaymentToken).where(PaymentToken.application_id==application_id,
        PaymentToken.provider_fingerprint==fingerprint).with_for_update().execution_options(populate_existing=True))
    if row is not None:
        if row.customer_id!=customer_id or row.state!=STATE or row.credential_revision!=expected_revision:
            raise ValueError("Conflicting token ownership or lifecycle")
        old,old_request=_decode(row,cfg,scope,today)
        if (UUID(old.transaction_index)!=UUID(token.transaction_index) or old.masked_pan!=token.masked_pan
                or old.expiry!=token.expiry or old_request!=request_id):
            raise ValueError("Conflicting token evidence")
        return row
    public="tok_"+secrets.token_urlsafe(32)
    data={"schema":1,"purpose":"iveri_sandbox_token_evidence",**scope,"public_token":public,
          "revision":expected_revision,"provider_app":str(UUID(cfg.test_application_id)),
          "index":str(UUID(token.transaction_index)),"masked_pan":token.masked_pan,
          "expiry":token.expiry,"request_id":request_id}
    row=PaymentToken(application_id=application_id,customer_id=customer_id,public_token=public,
        provider="iveri",credential_revision=expected_revision,provider_fingerprint=fingerprint,
        state=STATE,ciphertext=encrypt_local_secret(json.dumps(data,separators=(",",":"))))
    db.add(row);db.flush()
    return row


def inspect_sandbox_token(db, *, merchant_id, application_id, customer_id, public_token,
                          expected_version, expected_revision, today):
    cfg=_profile(db,merchant_id,application_id,expected_version,expected_revision)
    _fixture_customer(db,merchant_id,application_id,customer_id)
    row=db.scalar(select(PaymentToken).where(PaymentToken.application_id==application_id,
        PaymentToken.customer_id==customer_id,PaymentToken.public_token==public_token
        ).with_for_update().execution_options(populate_existing=True))
    if row is None or row.state!=STATE or row.credential_revision!=expected_revision:
        raise ValueError("Unavailable sandbox token")
    _decode(row,cfg,dict(merchant_id=merchant_id,application_id=application_id,customer_id=customer_id),today)
    return {"id":row.id,"state":row.state,"version":row.version,"profile_version":expected_version,
            "local_binding_valid":True,"provider_certified":False,"payment_enabled":False,
            "dispatch_enabled":False,"posting_enabled":False}


def revoke_sandbox_token(db, *, merchant_id, application_id, customer_id, public_token, expected_version):
    # Erasure is independent of the current profile version, encryption key and server opt-in.
    _fixture_customer(db,merchant_id,application_id,customer_id,active=False)
    if type(expected_version) is not int or expected_version<0:
        raise ValueError("Invalid token version")
    row=db.scalar(select(PaymentToken).where(PaymentToken.application_id==application_id,
        PaymentToken.customer_id==customer_id,PaymentToken.public_token==public_token
        ).with_for_update().execution_options(populate_existing=True))
    if row is None or row.state!=STATE or row.version!=expected_version:
        raise ValueError("Unavailable sandbox token or version conflict")
    row.state="revoked";row.ciphertext=None;row.version+=1
    db.flush()
    return {"id":row.id,"state":row.state,"version":row.version,"payment_enabled":False}


def certification_fixture(db, *, merchant_id, application_id, token_id, token_version,
                          expected_version, expected_revision, today):
    """Resolve only an encrypted fixed test fixture inside a locked claim."""
    cfg = _profile(db, merchant_id, application_id, expected_version, expected_revision)
    row = db.scalar(select(PaymentToken).where(
        PaymentToken.id == token_id, PaymentToken.application_id == application_id,
        PaymentToken.provider == "iveri", PaymentToken.state == STATE,
        PaymentToken.credential_revision == expected_revision,
        PaymentToken.version == token_version
    ).with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise ValueError("Stale or unavailable fixture")
    _fixture_customer(db, merchant_id, application_id, row.customer_id)
    scope = dict(merchant_id=merchant_id, application_id=application_id, customer_id=row.customer_id)
    token, _ = _decode(row, cfg, scope, today)
    return token
