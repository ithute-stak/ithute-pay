from __future__ import annotations

from typing import Annotated

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session
from database.models.user import User
from database.session import get_db
from utils.decode_encode_token import create_access_token as _create_access_token, decode_token


oauth2_scheme = OAuth2PasswordBearer(tokenUrl='/api/v1/auth/login', auto_error=False)
password_hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return password_hasher.verify(hashed_password, plain_password)
    except (VerifyMismatchError, InvalidHashError, ValueError, TypeError):
        return False


def _token_from_request(request: Request, bearer_token: str | None) -> str:
    token = bearer_token or request.cookies.get('ipb_access')
    if not token:
        raise HTTPException(status_code=401, detail='Authentication required')
    return token


def local_user_from_token(token: str, db: Session) -> User:
    payload = decode_token(token)
    if payload.get('token_type') != 'access':
        raise HTTPException(status_code=401, detail='Invalid local access token type')
    raw_user_id = payload.get('user_id') or payload.get('sub')
    if not raw_user_id:
        raise HTTPException(status_code=401, detail='Invalid local access token')
    user = db.get(User, str(raw_user_id))
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail='User account is unavailable')
    return user


def get_current_user(
    request: Request,
    bearer_token: Annotated[str | None, Depends(oauth2_scheme)] = None,
    db: Session = Depends(get_db),
) -> User:
    token = _token_from_request(request, bearer_token)
    return local_user_from_token(token, db)


def create_access_token(subject: str | dict, *, extra: dict | None = None) -> str:
    payload = dict(subject) if isinstance(subject, dict) else {'user_id': str(subject)}
    if extra:
        payload.update(extra)
    payload.setdefault('token_type', 'access')
    return _create_access_token(payload)


def authenticate_user(user: User) -> str:
    return create_access_token(
        str(user.id),
        extra={'role': str(user.role), 'token_type': 'access'},
    )


from services.security_service import generate_secret, sha256_text, verify_secret, webhook_signature  # noqa: E402
