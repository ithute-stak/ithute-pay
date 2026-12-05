"""Staging vault only. No conversion to an executable provider or network call."""
import json
from typing import Literal
from uuid import UUID
from urllib.parse import urlsplit
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from sqlalchemy import select
from database.models import Application, Merchant
from database.models.iveri import IVeriEnvironmentProfile
from services.crypto_service import encrypt_local_secret, decrypt_local_secret
from .credential_binding import require_key, _unique_fields
from .contracts import NEDBANK_PORTAL

Environment=Literal["sandbox","production"]
Product=Literal["collections","recurring","batch","refunds","payment_links","pos"]


class ReportingSettings(BaseModel):
    model_config=ConfigDict(extra="forbid")
    user_group: str=Field(pattern=r"^[0-9]{1,10}$")
    username: SecretStr=Field(min_length=1,max_length=16)
    password: SecretStr=Field(min_length=1,max_length=32)
    acquirer: str=Field(pattern=r"^[A-Za-z0-9]{3,32}$")
    merchant_usn: str=Field(pattern=r"^[0-9]{5,20}$")


class ProfileInput(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_version: int=Field(ge=0,le=2147483646,strict=True)
    certificate_id: UUID
    provider_application_id: UUID
    authentication: Literal["legacy","digest"]
    digest_secret: SecretStr | None=Field(default=None,min_length=1,max_length=512)
    currency: Literal["LSL","ZAR"]="LSL"
    products: list[Product]=Field(default_factory=list,max_length=6)
    callback_url: str | None=Field(default=None,max_length=512)
    three_ds_return_url: str | None=Field(default=None,max_length=512)
    reporting: ReportingSettings | None=None
    max_amount_minor: int | None=Field(default=None,gt=0,le=9999999999,strict=True)

    @model_validator(mode="after")
    def validate_profile(self):
        if not self.certificate_id.int or not self.provider_application_id.int:
            raise ValueError("Nonzero provider identifiers required")
        if self.authentication=="digest":
            if self.digest_secret is None:
                raise ValueError("Digest secret required")
            value=self.digest_secret.get_secret_value()
            if not value.isascii() or not value.isprintable() or not value.strip():
                raise ValueError("Invalid digest secret")
        elif self.digest_secret is not None:
            raise ValueError("Legacy authentication does not use a digest secret")
        if len(self.products)!=len(set(self.products)):
            raise ValueError("Duplicate product")
        for url in (self.callback_url,self.three_ds_return_url):
            if url is None:
                continue
            if any(ord(c)<33 or ord(c)>126 for c in url) or "\\" in url:
                raise ValueError("Invalid URL")
            parsed=urlsplit(url)
            if (parsed.scheme!="https" or not parsed.hostname or parsed.username is not None
                    or parsed.password is not None or parsed.query or parsed.fragment or parsed.port not in (None,443)):
                raise ValueError("HTTPS registration URL required")
        return self


def scope(db, merchant_id, application_id, environment, *, active=True):
    # Serialize profile changes within a merchant, including cross-environment checks.
    merchant=db.scalar(select(Merchant).where(Merchant.id==merchant_id,Merchant.status=="active")
        .with_for_update().execution_options(populate_existing=True))
    if merchant is None:
        raise LookupError("Merchant unavailable")
    app=db.scalar(select(Application).where(Application.id==application_id,
        Application.merchant_id==merchant_id,Application.environment==("test" if environment=="sandbox" else "live"))
        .with_for_update().execution_options(populate_existing=True))
    if app is None or (active and app.status!="active"):
        raise LookupError("Application unavailable")
    row=db.get(IVeriEnvironmentProfile,application_id,populate_existing=True,with_for_update=True)
    if row and row.environment!=environment:
        raise ValueError("Profile environment mismatch")
    return row


def _encode(data, merchant_id, application_id, environment, version):
    payload=data.model_dump(mode="json",exclude={"expected_version"})
    if data.digest_secret is not None:
        payload["digest_secret"]=data.digest_secret.get_secret_value()
    if data.reporting is not None:
        payload["reporting"]["username"]=data.reporting.username.get_secret_value()
        payload["reporting"]["password"]=data.reporting.password.get_secret_value()
    return encrypt_local_secret(json.dumps({"schema":1,"purpose":"iveri_environment_staging",
        "merchant_id":merchant_id,"application_id":application_id,"environment":environment,
        "version":version,"profile":payload},separators=(",",":")))


def _decode(row, merchant_id):
    require_key()
    try:
        data=json.loads(decrypt_local_secret(row.ciphertext),object_pairs_hook=_unique_fields)
        if (set(data)!={"schema","purpose","merchant_id","application_id","environment","version","profile"}
                or data["schema"]!=1 or data["purpose"]!="iveri_environment_staging"
                or data["merchant_id"]!=merchant_id or data["application_id"]!=row.application_id
                or data["environment"]!=row.environment or data["version"]!=row.version):
            raise ValueError("Scope mismatch")
        return ProfileInput.model_validate({**data["profile"],"expected_version":0})
    except Exception:
        raise ValueError("Invalid encrypted staged profile") from None


def summary(row, environment, merchant_id):
    valid=False
    profile=None
    if row and row.state=="staged":
        try:
            profile=_decode(row,merchant_id)
            valid=True
        except ValueError:
            pass
    # Local checks never authenticate with Nedbank or certify any payment product.
    try:
        require_key()
        key_ready=True
    except ValueError:
        key_ready=False
    local_checks={
        "dedicated_encryption_key":"pass" if key_ready else "blocked",
        "staged_profile":"pass" if row and row.state=="staged" else "blocked",
        "scope_bound_envelope":"pass" if valid else "blocked",
        "credential_format":"pass" if valid else "blocked",
        "requested_products":"pass" if profile and profile.products else "not_configured",
        "callback_registration":"pass" if profile and profile.callback_url else "not_configured",
        "three_ds_return_registration":"pass" if profile and profile.three_ds_return_url else "not_configured",
        "reporting_configuration":"pass" if profile and profile.reporting else "not_configured",
        "transaction_limit":"pass" if profile and profile.max_amount_minor else "not_configured",
    }
    external_checks={name:"unverified" for name in (
        "gateway_https_transport","provider_credential_authentication","environment_assignment",
        "currency_and_product_permissions","callback_authentication","three_ds_policy",
        "reporting_access","acquirer_certification","production_release_approval")}
    from database.config.config import settings
    return {"assessment_schema":1,"local_checks":local_checks,"external_checks":external_checks,
        "sandbox_tokenization_enabled":environment=="sandbox" and settings.IVERI_SANDBOX_TOKENIZATION_ENABLED is True,
        "activation_decision":"no_go","authentication_verified":False,"network_verified":False,
        "environment":environment,"provider_mode":"Test" if environment=="sandbox" else "Live",
        "gateway":NEDBANK_PORTAL,"version":row.version if row else 0,
        "state":row.state if row else "not_configured","configuration_valid":valid,
        "authentication":profile.authentication if profile else None,
        "currency":profile.currency if profile else None,"products":profile.products if profile else [],
        "reporting_configured":bool(profile and profile.reporting),
        "callback_configured":bool(profile and profile.callback_url),
        "three_ds_return_configured":bool(profile and profile.three_ds_return_url),
        "limit_configured":bool(profile and profile.max_amount_minor),
        "provider_certified":False,"dispatch_enabled":False,"posting_enabled":False,"live_enabled":False}


def save_profile(db, *, merchant_id, application_id, environment, data):
    require_key()
    row=scope(db,merchant_id,application_id,environment)
    if data.expected_version!=(row.version if row else 0):
        raise ValueError("Stale profile version")
    others=db.scalars(select(IVeriEnvironmentProfile).join(Application,Application.id==IVeriEnvironmentProfile.application_id)
        .where(Application.merchant_id==merchant_id,IVeriEnvironmentProfile.application_id!=application_id,
               IVeriEnvironmentProfile.state=="staged")).all()
    for other in others:
        if _decode(other,merchant_id).provider_application_id==data.provider_application_id:
            raise ValueError("Provider application already staged for another application")
    version=data.expected_version+1
    ciphertext=_encode(data,merchant_id,application_id,environment,version)
    if row is None:
        row=IVeriEnvironmentProfile(application_id=application_id,environment=environment)
    row.version=version
    row.ciphertext=ciphertext
    row.state="staged"
    db.add(row);db.flush()
    return summary(row,environment,merchant_id)


def revoke_profile(db, *, merchant_id, application_id, environment, expected_version):
    row=scope(db,merchant_id,application_id,environment,active=False)
    if row is None or row.version!=expected_version or row.state!="staged":
        raise ValueError("Stale or unavailable profile")
    row.version+=1
    row.ciphertext=""
    row.state="revoked"
    db.flush()
    return summary(row,environment,merchant_id)


def rehearse_sandbox_authentication(db, *, merchant_id, application_id, environment, expected_version, now):
    """Exercise the staged sandbox credential format and signing locally, never on the network."""
    from uuid import uuid4
    from .config import IVeriTestConfig
    from .authentication import DigestCredentials, prepare_signed_enquiry
    from .outbound_guard import validate_test_enquiry
    from .connectivity_probe import prepare_legacy_test_enquiry

    if environment!="sandbox":
        raise ValueError("Only sandbox authentication rehearsal is supported")
    row=scope(db,merchant_id,application_id,environment)
    if row is None or row.state!="staged" or row.version!=expected_version:
        raise ValueError("Current staged sandbox profile required")
    profile=_decode(row,merchant_id)
    cfg=IVeriTestConfig(str(profile.certificate_id),str(profile.provider_application_id))
    reference="offline-rehearsal-"+uuid4().hex
    if profile.authentication=="digest":
        credentials=DigestCredentials(cfg,profile.digest_secret.get_secret_value())
        prepared=prepare_signed_enquiry(credentials,reference=reference,now=now)
        validate_test_enquiry(credentials,prepared,reference=reference,now=now)
        signing="passed_locally"
    else:
        body=prepare_legacy_test_enquiry(cfg,reference)
        enquiry=json.loads(body)["Enquiry"]
        if enquiry["Mode"]!="Test" or enquiry["Command"]!="TransactionStatus":
            raise ValueError("Invalid legacy enquiry")
        signing="not_applicable"
    return {"schema_version":1,"environment":"sandbox","profile_version":row.version,
        "authentication":profile.authentication,"command":"TransactionStatus","mode":"Test",
        "credential_format":"passed_locally","enquiry_preparation":"passed_locally",
        "digest_signing":signing,"outcome":"offline_rehearsal_passed",
        "provider_authentication":"unverified","network_request_sent":False,
        "authentication_verified":False,"provider_certified":False,"execution_authorized":False,
        "dispatch_enabled":False,"posting_enabled":False,"live_enabled":False}
