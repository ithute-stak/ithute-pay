from __future__ import annotations

import hashlib
import hmac
import time
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.security import get_current_user
from core.developer_scopes import LENDING_MPESA_SCOPE, LENDING_MPESA_REQUEST_SCOPE, RECOVERY_PATH, RECOVERY_SCOPE, safe_test_scopes
from database.config.config import settings
from database.models.merchant import ApiKey, Application, Merchant
from database.models.tenancy import TenantMerchantContract
from database.models.user import User
from database.session import get_db
from services.security_service import sha256_text
from services.lending_company import find_binding, binding_active
from utils.convex import current_application_id, current_merchant_id

merchant_bearer = HTTPBearer(auto_error=False)

PLATFORM_ROLES = {
    'platform_super_admin', 'platform_admin', 'operations', 'finance',
    'developer', 'support', 'compliance', 'auditor',
}
PLATFORM_ADMIN_ROLES = {'platform_super_admin', 'platform_admin', 'operations', 'finance', 'developer'}


@dataclass(frozen=True)
class MerchantContext:
    api_key: ApiKey
    application: Application
    merchant: Merchant


def get_current_active_user(user: User = Depends(get_current_user)) -> User:
    if not user.is_active:
        raise HTTPException(status_code=403, detail='Account is inactive')
    return user


def require_platform_user(user: User = Depends(get_current_active_user)) -> User:
    if str(user.role) not in PLATFORM_ROLES:
        raise HTTPException(status_code=403, detail='Platform role required')
    return user


def require_platform_admin(user: User = Depends(get_current_active_user)) -> User:
    if str(user.role) not in PLATFORM_ADMIN_ROLES:
        raise HTTPException(status_code=403, detail='Platform administrator role required')
    return user


platform_admin = require_platform_admin


async def _verify_request_signature(request: Request, token: str, application_id: str) -> None:
    signature = request.headers.get('x-ipb-signature')
    timestamp = request.headers.get('x-ipb-timestamp')
    nonce = request.headers.get('x-ipb-nonce')
    if not any((signature, timestamp, nonce)) and not settings.API_SIGNATURE_REQUIRED_BY_DEFAULT:
        return
    if not signature or not timestamp or not nonce:
        raise HTTPException(status_code=401, detail='Signed requests require X-IPB-Timestamp, X-IPB-Nonce and X-IPB-Signature')
    try:
        stamp = int(timestamp)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail='Invalid request signature timestamp') from exc
    if abs(int(time.time()) - stamp) > settings.API_SIGNATURE_MAX_AGE_SECONDS:
        raise HTTPException(status_code=401, detail='Signed request timestamp is outside the allowed window')
    body = await request.body()
    body_hash = hashlib.sha256(body).hexdigest()
    canonical = f'{timestamp}\n{nonce}\n{request.method.upper()}\n{request.url.path}\n{body_hash}'.encode()
    expected = hmac.new(token.encode(), canonical, hashlib.sha256).hexdigest()
    supplied = signature.removeprefix('sha256=')
    if not hmac.compare_digest(expected, supplied):
        raise HTTPException(status_code=401, detail='Invalid request signature')
    if settings.REDIS_URL:
        try:
            import redis.asyncio as redis
            client = redis.from_url(settings.REDIS_URL, decode_responses=True)
            accepted = await client.set(
                f'ipb:nonce:{application_id}:{nonce}', '1',
                ex=settings.API_SIGNATURE_MAX_AGE_SECONDS, nx=True,
            )
            await client.aclose()
            if not accepted:
                raise HTTPException(status_code=409, detail='Request nonce has already been used')
        except HTTPException:
            raise
        except Exception:
            # Redis outages must not silently turn into payment duplication. Signed
            # requests still pass HMAC/timestamp validation; financial endpoints also
            # require Idempotency-Key for create operations.
            pass


async def get_merchant_context(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(merchant_bearer),
    db: Session = Depends(get_db),
) -> MerchantContext:
    if credentials is None:
        raise HTTPException(status_code=401, detail='API key required')
    token = credentials.credentials
    if not token.startswith(('ipb_test_', 'ipb_live_')):
        raise HTTPException(status_code=401, detail='Invalid API key')
    key = db.scalar(select(ApiKey).where(ApiKey.secret_hash == sha256_text(token)))
    if not key or key.revoked_at is not None:
        raise HTTPException(status_code=401, detail='Invalid or revoked API key')
    if key.expires_at is not None:
        expiry = key.expires_at.replace(tzinfo=timezone.utc) if key.expires_at.tzinfo is None else key.expires_at
        if expiry <= datetime.now(timezone.utc):
            raise HTTPException(status_code=401, detail='API key expired')
    application = db.get(Application, key.application_id)
    if not application or application.status != 'active':
        raise HTTPException(status_code=401, detail='Application inactive')
    merchant = db.get(Merchant, application.merchant_id)
    if not merchant or merchant.status != 'active':
        raise HTTPException(status_code=401, detail='Merchant inactive')
    # Dedicated discovery keys must never inherit legacy unrestricted payment
    # access. Keep this new scope exclusive to the read-only endpoint.
    discovery_scope = 'payments:capabilities:read'
    discovery_route = ('GET', '/api/v1/payments/capabilities')
    route = (request.method.upper(), request.url.path)
    scopes = set(key.scopes or [])
    if discovery_scope in scopes:
        if scopes != {discovery_scope} or route != discovery_route:
            raise HTTPException(status_code=403, detail='Discovery key is read-only')
        if application.environment != 'test' or not token.startswith('ipb_test_'):
            raise HTTPException(status_code=403, detail='Discovery requires a test application')
    recovery_route = route == ('POST', RECOVERY_PATH)
    if recovery_route or RECOVERY_SCOPE in scopes:
        if scopes != {RECOVERY_SCOPE} or not recovery_route:
            raise HTTPException(status_code=403, detail='Recovery key is read-only')
        if (application.environment not in {'test', 'live'}
                or not token.startswith(f'ipb_{application.environment}_')):
            raise HTTPException(status_code=403, detail='Recovery key environment mismatch')
    collection_scope = 'payments:collections:test'
    collection_route = (
        route in {('GET', '/api/v1/payments/collections'), ('POST', '/api/v1/payments/collections'),
                  ('POST', '/api/v1/payments/collections/loan-repayment-preview'),
                  ('POST', '/api/v1/payments/collections/mpesa-batch-preview'),
                  ('GET', '/api/v1/payments/collections/mpesa-collection-schedule'),
                  ('GET', '/api/v1/payments/collections/mpesa-mandate-fixtures'),
                  ('POST', '/api/v1/payments/collections/mpesa-mandate-fixtures'),
                  ('GET', '/api/v1/payments/collections/payfac-recurring-route-preview'),
                  ('POST', '/api/v1/payments/collections/payfac-loan-holds'),
                  ('POST', '/api/v1/payments/collections/lender-snapshots')}
        or (route[0] == 'POST' and re.fullmatch(r'/api/v1/payments/collections/mpesa-mandate-fixtures/[0-9a-f-]{36}/revoke', route[1]) is not None)
        or (route[0] == 'GET' and re.fullmatch(r'/api/v1/payments/collections/payfac-loan-holds/[0-9a-f-]{36}', route[1]) is not None)
        or (route[0] == 'GET' and re.fullmatch(r'/api/v1/payments/collections/lender-snapshots/[0-9a-f-]{36}', route[1]) is not None)
        or (route[0] == 'GET' and re.fullmatch(r'/api/v1/payments/collections/[0-9a-f-]{36}', route[1]) is not None)
        or (route[0] == 'POST' and re.fullmatch(r'/api/v1/payments/collections/[0-9a-f-]{36}/cancel', route[1]) is not None)
    )
    if collection_scope in scopes:
        if scopes != {collection_scope} or not collection_route:
            raise HTTPException(status_code=403, detail='Collection rehearsal key is restricted')
        if application.environment != 'test' or not token.startswith('ipb_test_'):
            raise HTTPException(status_code=403, detail='Collection rehearsal requires a test application')
    customer_scope = 'payments:customers:test'
    customer_route = (
        route in {('GET', '/api/v1/customers'), ('POST', '/api/v1/customers')}
        or (route[0] == 'GET' and re.fullmatch(r'/api/v1/customers/[0-9a-f-]{36}(?:/card-status)?', route[1]) is not None)
        or (route[0] == 'POST' and re.fullmatch(r'/api/v1/customers/[0-9a-f-]{36}/disable', route[1]) is not None)
        or (route[0] == 'GET' and re.fullmatch(r'/api/v1/customers/[0-9a-f-]{36}/payment-methods(?:/tok_[A-Za-z0-9_-]{24,64})?', route[1]) is not None)
        or (route[0] == 'POST' and re.fullmatch(r'/api/v1/customers/[0-9a-f-]{36}/payment-methods/tok_[A-Za-z0-9_-]{24,64}/revoke', route[1]) is not None)
    )
    if customer_scope in scopes:
        if scopes != {customer_scope} or not customer_route:
            raise HTTPException(status_code=403, detail='Customer rehearsal key is restricted')
        if application.environment != 'test' or not token.startswith('ipb_test_'):
            raise HTTPException(status_code=403, detail='Customer rehearsal requires a test application')
    batch_scope = 'payments:batches:test'
    batch_route = (
        route in {('GET', '/api/v1/payments/batches'), ('POST', '/api/v1/payments/batches')}
        or (route[0] == 'GET' and re.fullmatch(r'/api/v1/payments/batches/[0-9a-f-]{36}', route[1]) is not None)
    )
    if batch_scope in scopes:
        if scopes != {batch_scope} or not batch_route:
            raise HTTPException(status_code=403, detail='Batch rehearsal key is restricted')
        if application.environment != 'test' or not token.startswith('ipb_test_'):
            raise HTTPException(status_code=403, detail='Batch rehearsal requires a test application')
    refund_scope = 'payments:refunds:test'
    refund_route = (
        route == ('GET', '/api/v1/payments/refund-fixtures')
        or (route[0] in {'GET','POST'} and re.fullmatch(r'/api/v1/payments/refund-fixtures/[0-9a-f-]{36}/refunds', route[1]) is not None)
        or (route[0] == 'POST' and re.fullmatch(r'/api/v1/payments/refund-fixtures/[0-9a-f-]{36}/refunds/[0-9a-f-]{36}/cancel', route[1]) is not None)
    )
    if refund_scope in scopes:
        if scopes != {refund_scope} or not refund_route:
            raise HTTPException(status_code=403, detail='Refund rehearsal key is restricted')
        if application.environment != 'test' or not token.startswith('ipb_test_'):
            raise HTTPException(status_code=403, detail='Refund rehearsal requires a test application')
    request_scope = 'payments:requests:test'
    payment_request_route = (
        route in {('GET', '/api/v1/payments/card-requests'), ('POST', '/api/v1/payments/card-requests')}
        or (route[0] == 'GET' and re.fullmatch(r'/api/v1/payments/card-requests/[0-9a-f-]{36}', route[1]) is not None)
        or (route[0] == 'POST' and re.fullmatch(r'/api/v1/payments/card-requests/[0-9a-f-]{36}/cancel', route[1]) is not None)
    )
    if request_scope in scopes:
        if scopes != {request_scope} or not payment_request_route:
            raise HTTPException(status_code=403, detail='Payment request rehearsal key is restricted')
        if application.environment != 'test' or not token.startswith('ipb_test_'):
            raise HTTPException(status_code=403, detail='Payment request rehearsal requires a test application')
    pos_scope = 'payments:pos:test'
    pos_route = (
        route == ('GET', '/api/v1/payments/pos-terminals')
        or (route[0] in {'GET','POST'} and re.fullmatch(r'/api/v1/payments/pos-terminals/[0-9a-f-]{36}/sales', route[1]) is not None)
        or (route[0] == 'POST' and re.fullmatch(r'/api/v1/payments/pos-terminals/[0-9a-f-]{36}/revoke', route[1]) is not None)
    )
    if pos_scope in scopes:
        if scopes != {pos_scope} or not pos_route:
            raise HTTPException(status_code=403, detail='POS rehearsal key is restricted')
        if application.environment != 'test' or not token.startswith('ipb_test_'):
            raise HTTPException(status_code=403, detail='POS rehearsal requires a test application')
    settlement_scope = 'payments:settlements:test'
    settlement_route = route[0] == 'GET' and (
        route[1] == '/api/v1/payments/settlement-cases'
        or re.fullmatch(r'/api/v1/payments/settlement-cases/[0-9a-f-]{36}', route[1]) is not None)
    if settlement_scope in scopes:
        if scopes != {settlement_scope} or not settlement_route:
            raise HTTPException(status_code=403, detail='Settlement rehearsal key is restricted')
        if application.environment != 'test' or not token.startswith('ipb_test_'):
            raise HTTPException(status_code=403, detail='Settlement rehearsal requires a test application')
    disbursement_context_route = route == ('GET', '/api/v1/payments/payfac/context')
    disbursement_scope = 'payments:disbursements:test'
    disbursement_route = route[0] == 'GET' and (
        route[1] == '/api/v1/payments/payfac/events'
        or re.fullmatch(r'/api/v1/payments/payfac/events/evt_[A-Za-z0-9]{1,22}/webhook-preview', route[1]) is not None
        or re.fullmatch(r'/api/v1/payments/payfac/disbursements/[0-9a-f-]{36}(/readiness)?', route[1]) is not None
        or re.fullmatch(r'/api/v1/payments/payfac/beneficiaries/[0-9a-f-]{36}', route[1]) is not None)
    if disbursement_scope in scopes:
        if scopes != {disbursement_scope} or not (disbursement_route or disbursement_context_route):
            raise HTTPException(status_code=403, detail='Disbursement rehearsal key is read-only')
        if application.environment != 'test' or not token.startswith('ipb_test_'):
            raise HTTPException(status_code=403, detail='Disbursement rehearsal requires a test application')
    disbursement_submit_scope = 'payments:disbursements:submit:test'
    disbursement_submit_route = route[0] == 'POST' and (
        re.fullmatch(r'/api/v1/payments/payfac/(disbursements|beneficiaries)/[0-9a-f-]{36}', route[1]) is not None)
    if disbursement_submit_scope in scopes:
        if scopes != {disbursement_submit_scope} or not (disbursement_submit_route or disbursement_context_route):
            raise HTTPException(status_code=403, detail='Disbursement submission key is restricted')
        if application.environment != 'test' or not token.startswith('ipb_test_'):
            raise HTTPException(status_code=403, detail='Disbursement submission requires a test application')
    lending_mpesa_route = (
        route in {('POST', '/api/v1/payments/lending/mpesa/disbursement-preview'),
                  ('POST', '/api/v1/payments/lending/mpesa/checkout-preview'),
                  ('GET', '/api/v1/payments/lending/mpesa/disbursement-plans')}
        or (route[0] == 'GET' and re.fullmatch(r'/api/v1/payments/lending/mpesa/disbursement-plans/[0-9a-f-]{36}', route[1]) is not None)
    )
    if lending_mpesa_route or LENDING_MPESA_SCOPE in scopes:
        if (scopes != {LENDING_MPESA_SCOPE} or not lending_mpesa_route
                or application.environment != 'test' or not token.startswith('ipb_test_')):
            raise HTTPException(status_code=403, detail='Lending M-PESA rehearsal key is restricted')
    lending_request_route = (
        route in {('GET', '/api/v1/payments/lending/mpesa/requests/delivery'),
                  ('GET', '/api/v1/payments/lending/mpesa/requests/events'),
                  ('GET', '/api/v1/payments/lending/mpesa/requests/webhook-preview'),
                  ('POST', '/api/v1/payments/lending/mpesa/requests/reconcile-batch'),
                  ('POST', '/api/v1/payments/lending/mpesa/requests/disbursement'),
                  ('POST', '/api/v1/payments/lending/mpesa/requests/checkout'),
                  ('GET', '/api/v1/payments/lending/mpesa/requests'),
                  ('GET', '/api/v1/payments/lending/mpesa/requests/recover')}
        or (route[0] == 'GET' and re.fullmatch(r'/api/v1/payments/lending/mpesa/requests/[0-9a-f-]{36}(/reconciliation)?', route[1]) is not None)
        or (route[0] == 'POST' and re.fullmatch(r'/api/v1/payments/lending/mpesa/requests/[0-9a-f-]{36}/cancel', route[1]) is not None)
    )
    if lending_request_route or LENDING_MPESA_REQUEST_SCOPE in scopes:
        if (scopes != {LENDING_MPESA_REQUEST_SCOPE} or not lending_request_route
                or application.environment != 'test' or not token.startswith('ipb_test_')):
            raise HTTPException(status_code=403, detail='Lending M-PESA test request key is restricted')
    # Tenant API credentials have a separate fail-closed policy. Legacy
    # merchant applications without a tenant contract retain existing behavior.
    tenant = db.scalar(select(TenantMerchantContract).where(
        TenantMerchantContract.tenant_merchant_id == merchant.id,
    ))
    binding = find_binding(db, application.id)
    if (lending_mpesa_route or lending_request_route) and binding is None:
        raise HTTPException(status_code=403, detail="Reviewed lending company required")
    if binding is not None:
        # A bound test application must never fall through to legacy merchant
        # behavior even if the original tenant contract or owner changes.
        if (not binding_active(db, binding, application, tenant)
                or not token.startswith("ipb_test_") or key.expires_at is None
                or not safe_test_scopes(scopes) or len(key.scopes or []) != len(scopes)):
            raise HTTPException(status_code=403, detail="Reviewed lending test application required")
    if tenant is not None:
        route = (request.method.upper(), request.url.path)
        scopes = set(key.scopes or [])
        # Preserve narrowly scoped legacy onboarding while Phase 9 blocks
        # financial operations. Existing pre-tenant keys had empty scopes.
        onboarding = {
            ('GET', '/api/v1/merchant/tenancy/account'),
            ('GET', '/api/v1/merchant/tenancy/shortcodes'),
            ('POST', '/api/v1/merchant/tenancy/shortcodes'),
            ('GET', '/api/v1/merchant/tenancy/agreement'),
        }
        if route in onboarding:
            if scopes and 'tenancy:manage' not in scopes:
                raise HTTPException(status_code=403, detail='Tenant onboarding scope required')
            # Specific tenant-management handlers enforce contract state,
            # shortcode ownership and KYC. Never dispatch payments here.
        else:
            if (tenant.status != 'approved' or tenant.kyc_status != 'verified'
                    or tenant.custody_mode != 'own_shortcode'):
                raise HTTPException(status_code=403, detail='Tenant processing is unavailable')
            # No tenant live payment routing has been certified.
            if application.environment != 'test' or not token.startswith('ipb_test_'):
                raise HTTPException(status_code=403, detail='Tenant live credentials are not enabled')
            allowed_reads = {
                discovery_route: discovery_scope,
                ('POST', RECOVERY_PATH): RECOVERY_SCOPE,
                ('GET', '/api/v1/developer/events'): 'events:read',
                ('GET', '/api/v1/developer/webhook-endpoints'): 'webhooks:read',
            }
            now = datetime.now(timezone.utc)
            def utc(value):
                return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
            if (tenant.effective_at is not None and utc(tenant.effective_at) > now
                    or tenant.expires_at is not None and utc(tenant.expires_at) <= now):
                raise HTTPException(status_code=403, detail='Tenant contract not effective')
            required = LENDING_MPESA_REQUEST_SCOPE if lending_request_route else LENDING_MPESA_SCOPE if lending_mpesa_route else disbursement_submit_scope if disbursement_submit_route else disbursement_scope if disbursement_route else settlement_scope if settlement_route else pos_scope if pos_route else request_scope if payment_request_route else refund_scope if refund_route else batch_scope if batch_route else customer_scope if customer_route else collection_scope if collection_route else allowed_reads.get(route)
            if disbursement_context_route:
                # Both exclusive PayFac credentials may inspect only their own
                # authenticated identity; no other tenant scope is added.
                required = next(iter(scopes)) if scopes in (
                    {disbursement_scope}, {disbursement_submit_scope}) else None
            if required is None or '*' in scopes or not scopes or required not in scopes:
                raise HTTPException(status_code=403, detail='Tenant API action is not authorized')
    await _verify_request_signature(request, token, application.id)
    key.last_used_at = datetime.now(timezone.utc)
    db.add(key)
    db.commit()
    current_application_id.set(str(application.id))
    current_merchant_id.set(str(merchant.id))
    return MerchantContext(api_key=key, application=application, merchant=merchant)


merchant_context = get_merchant_context


def idempotency_key(value: str | None = Header(default=None, alias='Idempotency-Key')) -> str:
    if not value or not value.strip():
        raise HTTPException(status_code=400, detail='Idempotency-Key header is required')
    value = value.strip()
    if len(value) > 200:
        raise HTTPException(status_code=400, detail='Idempotency-Key is too long')
    return value


def require_scope(scope: str):
    async def dependency(context: MerchantContext = Depends(get_merchant_context)) -> MerchantContext:
        scopes = set(context.api_key.scopes or [])
        if scopes and '*' not in scopes and scope not in scopes:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f'API key is missing required scope: {scope}')
        return context
    return dependency


current_user = get_current_active_user
