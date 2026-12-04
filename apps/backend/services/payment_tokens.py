"""Internal synthetic token fixtures only. No provider verification or payment authority."""
import hashlib
import json
import secrets
from uuid import UUID
from sqlalchemy import select
from database.models import PaymentCustomer, PaymentToken, ProviderConfiguration
from providers.iveri.cards import CardToken
from providers.iveri.credential_binding import require_key, open_credentials, credential_revision
from services.crypto_service import encrypt_local_secret, decrypt_local_secret
from .collection_drafts import _scope


def _customer(db, merchant_id, application_id, customer_id):
    row=db.scalar(select(PaymentCustomer).where(PaymentCustomer.id==customer_id,
        PaymentCustomer.application_id==application_id,
        PaymentCustomer.application_id.in_(_scope(merchant_id,application_id))
    ).with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise ValueError("Unavailable scoped customer")
    return row


def _revision(db,merchant_id,application_id):
    require_key()
    row=db.scalar(select(ProviderConfiguration).where(
        ProviderConfiguration.merchant_id==merchant_id,
        ProviderConfiguration.application_id==application_id,
        ProviderConfiguration.provider=="iveri",ProviderConfiguration.environment=="sandbox",
        ProviderConfiguration.mode=="disabled",ProviderConfiguration.enabled.is_(False)
    ).with_for_update().execution_options(populate_existing=True))
    if row is None or not row.api_key_ciphertext:
        raise ValueError("Unavailable test configuration")
    credentials=open_credentials(row.api_key_ciphertext,merchant_id=merchant_id,application_id=application_id)
    return credential_revision(row.api_key_ciphertext),str(UUID(credentials.config.test_application_id))


def register_fixture(db, *, merchant_id, application_id, customer_id, token: CardToken):
    customer=_customer(db,merchant_id,application_id,customer_id)
    if customer.state!="active" or type(token) is not CardToken:
        raise ValueError("Unavailable customer or fixture")
    revision,provider_app=_revision(db,merchant_id,application_id)
    index=str(UUID(token.transaction_index))
    fingerprint=hashlib.sha256((provider_app+":"+index).encode("ascii")).hexdigest()
    existing=db.scalar(select(PaymentToken).where(PaymentToken.application_id==application_id,
        PaymentToken.provider_fingerprint==fingerprint))
    if existing is not None:
        if existing.customer_id!=customer_id or existing.state!="fixture" or existing.credential_revision!=revision:
            raise ValueError("Conflicting token ownership or lifecycle")
        old=resolve_fixture(db,merchant_id=merchant_id,application_id=application_id,
                            customer_id=customer_id,public_token=existing.public_token)
        if (str(UUID(old.transaction_index)),old.masked_pan,old.expiry)!=(index,token.masked_pan,token.expiry):
            raise ValueError("Conflicting token details")
        return existing
    public="tok_"+secrets.token_urlsafe(32)
    data={"schema":1,"merchant_id":merchant_id,"application_id":application_id,"customer_id":customer_id,
          "public_token":public,"revision":revision,"provider_app":provider_app,
          "index":index,"masked_pan":token.masked_pan,"expiry":token.expiry}
    row=PaymentToken(application_id=application_id,customer_id=customer_id,public_token=public,
        provider="iveri",credential_revision=revision,provider_fingerprint=fingerprint,
        ciphertext=encrypt_local_secret(json.dumps(data,separators=(",",":"))))
    db.add(row);db.flush()
    return row


def resolve_fixture(db, *, merchant_id, application_id, customer_id, public_token):
    customer=_customer(db,merchant_id,application_id,customer_id)
    if customer.state!="active":
        raise ValueError("Customer disabled")
    revision,provider_app=_revision(db,merchant_id,application_id)
    row=db.scalar(select(PaymentToken).where(PaymentToken.application_id==application_id,
        PaymentToken.customer_id==customer_id,PaymentToken.public_token==public_token
    ).with_for_update().execution_options(populate_existing=True))
    if row is None or row.state!="fixture" or row.credential_revision!=revision or not row.ciphertext:
        raise ValueError("Unavailable scoped fixture")
    try:
        data=json.loads(decrypt_local_secret(row.ciphertext))
        expected={"schema":1,"merchant_id":merchant_id,"application_id":application_id,
            "customer_id":customer_id,"public_token":public_token,"revision":revision,"provider_app":provider_app}
        if any(data.get(k)!=v for k,v in expected.items()):
            raise ValueError("Scope mismatch")
        token=CardToken(data["index"],data["masked_pan"],data["expiry"])
        fingerprint=hashlib.sha256((provider_app+":"+str(UUID(token.transaction_index))).encode("ascii")).hexdigest()
        if fingerprint!=row.provider_fingerprint:
            raise ValueError("Identity mismatch")
        return token
    except Exception:
        raise ValueError("Invalid encrypted token fixture") from None


def revoke_fixture(db, *, merchant_id, application_id, customer_id, public_token, expected_version):
    _customer(db,merchant_id,application_id,customer_id)
    if type(expected_version) is not int or expected_version<0:
        raise ValueError("Invalid token version")
    row=db.scalar(select(PaymentToken).where(PaymentToken.application_id==application_id,
        PaymentToken.customer_id==customer_id,PaymentToken.public_token==public_token
    ).with_for_update().execution_options(populate_existing=True))
    if row is None or row.state!="fixture" or row.version!=expected_version:
        raise ValueError("Token unavailable or version conflict")
    row.state="revoked";row.ciphertext=None;row.version+=1
    db.flush()
    return row


def token_payload(row):
    return {"payment_token":row.public_token,"customer_id":row.customer_id,
            "provider":row.provider,"state":row.state,"version":row.version,"payment_enabled":False}
