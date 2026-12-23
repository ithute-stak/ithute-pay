"""Regression checks for retiring central identity without granting platform access."""
from uuid import uuid4
from unittest.mock import patch

import jwt
from sqlalchemy import select

from database.models import User
from database.session import SessionLocal
from services import ithute_push


def test_external_owner_cannot_create_an_ipay_account(client):
    email = f"{uuid4()}@example.com"
    token = jwt.encode(dict(email=email, sub=str(uuid4()), is_platform_admin=True,
                            token_type="access"), "test-only-untrusted-signing-key-00000000", algorithm="HS256")
    response = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer "+token})
    assert response.status_code == 401
    with SessionLocal() as db:
        assert db.scalar(select(User).filter_by(email=email)) is None


def test_disabled_routes_and_refresh(client):
    for name in ("start", "status", "callback"):
        assert client.get("/api/v1/auth/ithute/"+name).status_code == 404
    assert client.post("/api/v1/auth/ithute/link/start").status_code == 404
    client.cookies.set("ipb_ithute_refresh", "old")
    assert client.post("/api/v1/auth/refresh").status_code == 401


def test_push_never_exchanges_a_user_token(monkeypatch):
    monkeypatch.setattr(ithute_push.settings, "ITHUTE_PUSH_ENABLED", True)
    monkeypatch.setattr(ithute_push.settings, "IPAY_PUSH_BEARER_TOKEN", "test-push-only")
    with patch.object(ithute_push.httpx, "post") as post:
        post.return_value.json.return_value = {"queued": True}
        ithute_push.send_notification(recipient_sub="fixture",title="Test",body="Example")
        post.assert_called_once()
        assert post.call_args.args[0].endswith("/v1/messages")
        assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer test-push-only"
