"""Isolated synthetic playground. Run one worker on a private Unix socket only."""
import os
import secrets
import shutil
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

from database.config.config import settings
from database.models import ApiKey, Application, Merchant, TenantUserMembership, User
from database.session import SessionLocal, engine
from routers.card_playground import Run, _sandbox, signed_headers
from routers.tenant_portal import _tenant_app_manager
from services.lending_company import find_binding
from services.security_service import sha256_text


@asynccontextmanager
async def startup(app):
    if (not settings.is_test or str(engine.url) != "sqlite:////tmp/playground.db"
            or settings.REDIS_URL or settings.MPESA_ENABLED or settings.IVERI_LIVE_CAPTURE_ENABLED
            or settings.IVERI_LIVE_VAULT_KEY_HEX or settings.IVERI_SANDBOX_TOKENIZATION_ENABLED
            or settings.IVERI_SANDBOX_3DS_ENABLED or settings.IVERI_SANDBOX_TOKEN_DEBIT_ENABLED
            or settings.IVERI_SANDBOX_DEBIT_TEST_ENABLED or not settings.API_SIGNATURE_REQUIRED_BY_DEFAULT
            or os.getenv("IPAY_SANDBOX_3DS_DEBIT_APPROVED") == "1"):
        raise RuntimeError("Unsafe QA runtime")
    path = Path("/tmp/playground.db")
    with path.open("xb") as dest, Path("/fixture/merchant.db").open("rb") as src:
        shutil.copyfileobj(src, dest)
    with SessionLocal() as db:
        merchant = db.scalars(select(Merchant).filter_by(slug="ipay-qa", status="active")).one()
        application = db.scalars(select(Application)).one()
        user = db.scalars(select(User)).one()
        member = db.scalars(select(TenantUserMembership)).one()
        if (application.merchant_id != merchant.id or application.environment != "test"
                or application.status != "active" or find_binding(db, application.id)
                or not user.is_active or user.role != "merchant_user" or member.role != "developer"
                or member.user_id != user.id or member.merchant_id != merchant.id
                or db.scalar(select(ApiKey.id)) is not None):
            raise RuntimeError("Unexpected QA fixture")
        _tenant_app_manager(db, user, merchant.id)
        app.state.identity = {"merchant": merchant.id, "application": application.id}
    try:
        yield
    finally:
        engine.dispose()
        path.unlink(missing_ok=True)


app = FastAPI(openapi_url=None, lifespan=startup)


@app.get("/identity")
def identity():
    return app.state.identity


@app.get("/read")
async def read(request: Request, run: Run = Query()):
    if (len(request.query_params.multi_items()) != len(request.query_params)
            or str(run.merchant) != app.state.identity["merchant"]
            or str(run.application) != app.state.identity["application"]):
        raise HTTPException(403)
    _, scope, target = run.target()
    token = "ipb_test_" + secrets.token_hex(32)
    with SessionLocal() as db:
        key = ApiKey(application_id=str(run.application), prefix=token[:16], last4=token[-4:],
                     secret_hash=sha256_text(token), scopes=[scope],
                     expires_at=datetime.now(timezone.utc) + timedelta(seconds=60))
        db.add(key)
        db.commit()
        key_id = key.id
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_sandbox, raise_app_exceptions=False),
                                     base_url="https://sandbox.invalid", follow_redirects=False) as client:
            result = await client.get(target, headers=signed_headers(token, target))
        if result.status_code != 200:
            raise HTTPException(404 if result.status_code == 404 else 503)
        return JSONResponse(result.json(), headers={"Cache-Control": "no-store"})
    finally:
        with SessionLocal() as db:
            db.delete(db.get(ApiKey, key_id))
            db.commit()
