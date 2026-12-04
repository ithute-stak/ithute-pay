"""Administrative configuration only. Does not enable routing or issue API keys."""
from uuid import UUID
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from starlette.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, SecretStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from database.config.config import settings
from database.models import Application, Merchant, ProviderConfiguration, User
from database.session import get_db
from routers.merchant_network_admin import _network_admin
from providers.iveri.credential_binding import seal_credentials
from services.audit import write_audit
from providers.iveri.config import IVeriTestConfig
from providers.iveri.authentication import DigestCredentials

class CredentialRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        async def guarded(request: Request):
            try:
                response = await handler(request)
            except RequestValidationError:
                response = JSONResponse(status_code=422, content={"detail": "Invalid test configuration"})
            except HTTPException:
                raise
            except Exception:
                # Never send exception text (including SQL parameters) to global logging.
                response = JSONResponse(status_code=500, content={"detail": "Configuration operation failed"})
            response.headers["Cache-Control"] = "no-store"
            return response
        return guarded


router = APIRouter(prefix="/admin/iveri", tags=["iVeri test configuration"], route_class=CredentialRoute)


class TestConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    certificate_id: UUID
    test_application_id: UUID
    digest_secret: SecretStr = Field(min_length=1, max_length=512)


def _application(db, merchant_id, application_id):
    app = db.scalar(select(Application).join(Merchant, Merchant.id == Application.merchant_id)
        .where(Application.id == application_id, Application.merchant_id == merchant_id,
               Application.environment == "test", Merchant.status == "active").with_for_update())
    if app is None:
        raise HTTPException(404, "Test application not found")
    return app


def _configuration(db, merchant_id, application_id):
    return db.scalar(select(ProviderConfiguration).where(
        ProviderConfiguration.provider == "iveri",
        ProviderConfiguration.merchant_id == merchant_id,
        ProviderConfiguration.application_id == application_id).with_for_update())


def _summary(row):
    return {"configured": row is not None, "environment": "sandbox",
            "has_credentials": bool(row and row.api_key_ciphertext),
            "dispatch_enabled": False, "live_enabled": False}


@router.get("/merchants/{merchant_id}/applications/{application_id}")
def retrieve(merchant_id: str, application_id: str, db: Session = Depends(get_db),
             user: User = Depends(_network_admin)):
    _application(db, merchant_id, application_id)
    return _summary(_configuration(db, merchant_id, application_id))


@router.put("/merchants/{merchant_id}/applications/{application_id}")
def provision(merchant_id: str, application_id: str, data: TestConfiguration,
              db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    _application(db, merchant_id, application_id)
    # Do not use the crypto helper's fallback to the authentication signing key.
    if not settings.DATA_ENCRYPTION_KEY or len(settings.DATA_ENCRYPTION_KEY) < 32 or settings.DATA_ENCRYPTION_KEY == settings.SECRET_KEY:
        raise HTTPException(503, "Dedicated data encryption key required")
    try:
        cfg = IVeriTestConfig(str(data.certificate_id), str(data.test_application_id))
        credentials = DigestCredentials(cfg, data.digest_secret.get_secret_value())
        encrypted = seal_credentials(credentials, merchant_id=merchant_id, application_id=application_id)
    except ValueError:
        raise HTTPException(422, "Invalid test configuration") from None
    row = _configuration(db, merchant_id, application_id)
    if row is None:
        row = ProviderConfiguration(merchant_id=merchant_id, application_id=application_id,
                                    provider="iveri")
    row.environment = "sandbox"
    row.mode = "disabled"
    row.enabled = False
    row.market = "iveri"
    row.country = "LES"
    row.currency = "LSL"
    row.api_key_ciphertext = encrypted
    row.metadata_json = {"purpose": "test_configuration_only"}
    db.add(row)
    db.flush()
    write_audit(db, actor_type="user", actor_id=user.id, action="iveri.test_configuration.saved",
                resource_type="provider_configuration", resource_id=row.id, merchant_id=merchant_id,
                metadata={"application_id": application_id, "dispatch_enabled": False})
    db.commit()
    return _summary(row)


@router.delete("/merchants/{merchant_id}/applications/{application_id}")
def revoke(merchant_id: str, application_id: str, db: Session = Depends(get_db),
           user: User = Depends(_network_admin)):
    _application(db, merchant_id, application_id)
    row = _configuration(db, merchant_id, application_id)
    if row:
        row.api_key_ciphertext = None
        row.enabled = False
        row.mode = "disabled"
        write_audit(db, actor_type="user", actor_id=user.id, action="iveri.test_configuration.revoked",
                    resource_type="provider_configuration", resource_id=row.id,
                    merchant_id=merchant_id, metadata={"application_id": application_id})
        db.commit()
    return _summary(row)


class PrepareDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    estimated_provider_cost: Decimal = Field(ge=0, max_digits=10, decimal_places=2)


@router.post("/merchants/{merchant_id}/applications/{application_id}/drafts/{draft_id}/prepare")
def prepare_draft(merchant_id: str, application_id: str, draft_id: str, data: PrepareDraft,
                  db: Session = Depends(get_db), user: User = Depends(_network_admin)):
    from providers.iveri.preparation import prepare_test_attempt
    try:
        result = prepare_test_attempt(db, merchant_id=merchant_id, application_id=application_id,
            draft_id=draft_id, estimated_provider_cost=data.estimated_provider_cost)
        write_audit(db, actor_type="user", actor_id=str(user.id), action="iveri.draft.prepared",
            resource_type="iveri_transaction_draft", resource_id=draft_id, merchant_id=merchant_id,
            metadata={"attempt_id":result["attempt_id"],"dispatch_enabled":False})
        db.commit()
        return result
    except ValueError:
        db.rollback()
        raise HTTPException(409, "Test preparation unavailable or conflicting terms") from None


@router.get("/merchants/{merchant_id}/applications/{application_id}/readiness")
def readiness(merchant_id: str, application_id: str, db: Session = Depends(get_db),
              user: User = Depends(_network_admin)):
    from providers.iveri.readiness import sandbox_readiness
    _application(db, merchant_id, application_id)
    return sandbox_readiness(db, merchant_id=merchant_id, application_id=application_id)
