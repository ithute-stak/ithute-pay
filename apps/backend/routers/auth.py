from __future__ import annotations

from datetime import timedelta
import secrets
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.responses import JSONResponse

from core.access_control import get_current_active_user
from core.security import authenticate_user, hash_password, verify_password
from database.config.config import settings
from database.models.user import User
from database.schemas.auth import LoginRequest, MeResponse, RefreshResponse, TokenResponse, WebSocketSessionResponse
from database.session import get_db
from services.auth_sessions import issue_session, revoke_session, rotate_session
from utils.decode_encode_token import create_token


_DUMMY_PASSWORD = hash_password(secrets.token_urlsafe(32))
router = APIRouter(prefix='/auth', tags=['Authentication'])
WS_SESSION_COOKIE = 'ipb_ws_session'
CENTRAL_REFRESH_COOKIE = 'ipb_ithute_refresh'


def _common_cookie() -> dict:
    return dict(secure=settings.cookie_secure, samesite=settings.COOKIE_SAMESITE, domain=settings.COOKIE_DOMAIN)


def _set_auth_cookies(response: Response, access: str, refresh: str, csrf: str) -> None:
    common = _common_cookie()
    response.set_cookie('ipb_access', access, httponly=True, max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60, path='/', **common)
    response.set_cookie('ipb_refresh', refresh, httponly=True, max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400, path='/api/v1/auth', **common)
    response.set_cookie('ipb_csrf', csrf, httponly=False, max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400, path='/', **common)
    response.delete_cookie(CENTRAL_REFRESH_COOKIE, path='/api/v1/auth', domain=settings.COOKIE_DOMAIN)


def _clear_auth_cookies(response: Response) -> None:
    for name, path in [
        ('ipb_access', '/'),
        ('ipb_refresh', '/api/v1/auth'),
        (CENTRAL_REFRESH_COOKIE, '/api/v1/auth'),
        ('ipb_csrf', '/'),
        (WS_SESSION_COOKIE, '/api/v1/ws'),
    ]:
        response.delete_cookie(name, path=path, domain=settings.COOKIE_DOMAIN)


@router.post('/login', response_model=TokenResponse)
def login(payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)) -> TokenResponse:
    user = db.scalar(select(User).where(User.email == payload.email.strip().lower()))
    valid = verify_password(payload.password, user.password_hash if user else _DUMMY_PASSWORD)
    if not valid or not user:
        raise HTTPException(status_code=401, detail='Invalid email or password')
    if not user.is_active:
        raise HTTPException(status_code=403, detail='Account is inactive')
    access = authenticate_user(user)
    _session, refresh, csrf = issue_session(db, user_id=user.id, request=request)
    db.commit()
    _set_auth_cookies(response, access, refresh, csrf)
    return TokenResponse(access_token=access, expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60)


@router.post('/refresh', response_model=RefreshResponse)
def refresh(request: Request, response: Response, db: Session = Depends(get_db)) -> RefreshResponse:
    refresh_token = request.cookies.get('ipb_refresh')
    if not refresh_token:
        raise HTTPException(status_code=401, detail='Refresh token missing')
    try:
        session, new_refresh, csrf = rotate_session(db, refresh_token=refresh_token, request=request)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    user = db.get(User, session.user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail='User unavailable')
    access = authenticate_user(user)
    db.commit()
    _set_auth_cookies(response, access, new_refresh, csrf)
    return RefreshResponse(access_token=access, expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60)


@router.post('/logout')
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    local_refresh = request.cookies.get('ipb_refresh')
    if local_refresh:
        revoke_session(db, local_refresh)
        db.commit()
    _clear_auth_cookies(response)
    return {'message': 'Signed out'}


@router.get('/me', response_model=MeResponse)
def me(user: User = Depends(get_current_active_user)) -> MeResponse:
    return MeResponse.model_validate(user)


@router.post('/websocket-session', response_model=WebSocketSessionResponse)
def create_websocket_session(current_user: User = Depends(get_current_active_user)):
    token = create_token(
        {'user_id': str(current_user.id), 'role': current_user.role, 'token_type': 'websocket'},
        timedelta(seconds=settings.WEBSOCKET_SESSION_TTL_SECONDS),
    )
    response = JSONResponse(WebSocketSessionResponse(expires_in=settings.WEBSOCKET_SESSION_TTL_SECONDS).model_dump(mode='json'))
    response.set_cookie(
        key=WS_SESSION_COOKIE,
        value=token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.COOKIE_SAMESITE,
        max_age=settings.WEBSOCKET_SESSION_TTL_SECONDS,
        path='/api/v1/ws',
        domain=settings.COOKIE_DOMAIN,
    )
    return response
