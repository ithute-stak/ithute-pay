from __future__ import annotations

from typing import Any

import httpx

from database.config.config import settings


class IthutePushDisabled(RuntimeError):
    pass


class IthutePushUnavailable(RuntimeError):
    pass


def _push_url(path: str) -> str:
    return f"{settings.ITHUTE_PUSH_URL.rstrip('/')}/{path.lstrip('/')}"


def _service_token() -> str:
    if not settings.ITHUTE_PUSH_ENABLED or not settings.IPAY_PUSH_BEARER_TOKEN:
        raise IthutePushDisabled("No iPay push credential configured")
    if not settings.ITHUTE_PUSH_URL.startswith("https://"):
        raise IthutePushDisabled("HTTPS required")
    return settings.IPAY_PUSH_BEARER_TOKEN


def send_notification(
    *,
    recipient_sub: str,
    title: str,
    body: str,
    route: str | None = None,
    sound: str | None = 'default',
    data: dict[str, Any] | None = None,
    ttl_seconds: int = 3600,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    token = _service_token()
    headers = {'Authorization': f'Bearer {token}'}
    if idempotency_key:
        headers['Idempotency-Key'] = idempotency_key[:128]
    try:
        response = httpx.post(
            _push_url('/v1/messages'),
            headers=headers,
            json={
                'recipient_sub': recipient_sub,
                'title': title,
                'body': body,
                'route': route,
                'sound': sound,
                'data': data or {},
                'ttl_seconds': ttl_seconds,
            },
            timeout=settings.ITHUTE_PUSH_HTTP_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise IthutePushUnavailable('Unable to queue !thute Push notification') from exc
    if not isinstance(payload, dict):
        raise IthutePushUnavailable('!thute Push returned an invalid response')
    return payload
