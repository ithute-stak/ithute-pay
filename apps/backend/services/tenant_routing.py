from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from database.models import Application
from integrations.registry import get_provider


def normalize_business_shortcode(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    if not text.isdigit() or not 4 <= len(text) <= 12:
        raise HTTPException(status_code=422, detail="M-Pesa business shortcode must contain 4 to 12 digits")
    return text


def business_shortcode_from_metadata(metadata: Any) -> str | None:
    if not isinstance(metadata, dict):
        return None
    return normalize_business_shortcode(metadata.get("business_shortcode"))


def resource_business_shortcode(resource: Any) -> str | None:
    return business_shortcode_from_metadata(getattr(resource, "metadata_json", None))


def provider_for_resource(
    db: Session,
    resource: Any,
    *,
    provider_name: str | None = None,
    application_id: str | None = None,
):
    """Resolve the resource's own merchant profile; the shortcode is a match, not an override."""
    name = str(provider_name or getattr(resource, "provider", "mpesa")).strip().lower()
    if name != "mpesa":
        raise HTTPException(status_code=409, detail="Only M-PESA is an approved payment provider")
    resource_application = getattr(resource, "application_id", None)
    if application_id and resource_application and application_id != resource_application:
        raise HTTPException(status_code=409, detail="Payment application mismatch")
    scope = application_id or resource_application
    merchant_id = getattr(resource, "merchant_id", None)
    if merchant_id and scope:
        application = db.get(Application, scope)
        if application is None or application.merchant_id != merchant_id:
            raise HTTPException(status_code=409, detail="Payment merchant mismatch")
    if not scope:
        raise HTTPException(status_code=409, detail="Payment resource requires an application")
    return get_provider(
        name, db=db, application_id=scope,
        expected_shortcode=resource_business_shortcode(resource),
    )
