"""Read-only sandbox runner. Use server-side keys for fixed in-process GET requests."""
import hashlib
import hmac
import re
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.access_control import get_current_active_user
from database.models import ApiKey, Application, User
from database.session import get_db
from routers import customers, payment_capabilities
from routers.tenant_portal import _tenant_app_manager
from services.lending_company import find_binding
from services.security_service import sha256_text

router = APIRouter(prefix="/tenant-portal/card-playground", tags=["Sandbox playground"])
# Only these handlers are mounted here. They retain the normal API key, signature,
# contract, scope and customer ownership checks. No requests leave this process.
_sandbox = FastAPI(openapi_url=None)
_sandbox.include_router(customers.router, prefix="/api/v1")
_sandbox.include_router(payment_capabilities.router, prefix="/api/v1")
KEYS = Path("/run/secrets/ipay_playground")


class Run(BaseModel):
    model_config = ConfigDict(extra="forbid")
    merchant: UUID
    application: UUID
    operation: Literal["capabilities", "customers", "customer", "status", "methods"]
    customer: UUID | None = None
    limit: int | None = Field(default=None, ge=1, le=20)

    def target(self):
        if (self.customer is not None) != (self.operation in {"customer", "status", "methods"}):
            raise HTTPException(422, "Check the customer ID")
        if self.limit is not None and self.operation not in {"customers", "methods"}:
            raise HTTPException(422, "Unexpected limit")
        if self.operation == "capabilities":
            return "capabilities", "payments:capabilities:read", "/api/v1/payments/capabilities?currency=LSL"
        path = "/api/v1/customers"
        if self.customer:
            path += "/" + str(self.customer)
        path += {"status": "/card-status", "methods": "/payment-methods"}.get(self.operation, "")
        if self.operation in {"customers", "methods"}:
            path += f"?limit={self.limit or 5}"
        return "customers", "payments:customers:test", path


def authorize(run: Run, user: User, db: Session, group: str, scope: str):
    merchant, app = str(run.merchant), str(run.application)
    _tenant_app_manager(db, user, merchant)
    denied = HTTPException(403, "Sandbox access unavailable")
    if not db.scalar(select(Application.id).filter_by(
            id=app, merchant_id=merchant, environment="test", status="active")) or find_binding(db, app):
        raise denied
    try:
        secret = (KEYS / app / group).read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        raise denied from None
    if not re.fullmatch(r"ipb_test_[A-Za-z0-9_-]{20,180}", secret):
        raise denied
    key = db.scalar(select(ApiKey).filter_by(application_id=app, secret_hash=sha256_text(secret)))
    if (not key or key.revoked_at or key.scopes != [scope] or not key.expires_at
            or key.expires_at.replace(tzinfo=timezone.utc) <= datetime.now(timezone.utc)):
        raise denied
    return secret


def signed_headers(secret, target):
    stamp, nonce = str(int(time.time())), secrets.token_hex(16)
    message = "\n".join([stamp, nonce, "GET", target.partition("?")[0], hashlib.sha256(b"").hexdigest()])
    return {"Authorization": "Bearer " + secret, "X-IPB-Timestamp": stamp, "X-IPB-Nonce": nonce,
            "X-IPB-Signature": hmac.digest(secret.encode(), message.encode(), "sha256").hex()}


@router.get("")
async def execute(request: Request, run: Run = Query(), db: Session = Depends(get_db),
                  user: User = Depends(get_current_active_user)):
    if (request.headers.get("X-IPay-Playground") != "1"
            or len(request.query_params.multi_items()) != len(request.query_params)):
        raise HTTPException(400, "Invalid playground request")
    group, scope, target = run.target()
    secret = authorize(run, user, db, group, scope)
    # Release the outer connection before the inner router obtains its own.
    db.rollback()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_sandbox, raise_app_exceptions=False),
                                 base_url="https://sandbox.invalid", follow_redirects=False) as client:
        result = await client.get(target, headers=signed_headers(secret, target))
    headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
    if result.status_code != 200:
        status = result.status_code if result.status_code in (403, 404, 409, 422, 429) else 502
        return JSONResponse({"detail": "Sandbox request unavailable"}, status_code=status, headers=headers)
    return JSONResponse(result.json(), headers=headers)
