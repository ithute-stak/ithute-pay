from fastapi import APIRouter
from routers.mpesa_pass_through_preview import router as mpesa_pass_through_preview_router
from routers.mpesa_pass_through_operations import router as mpesa_pass_through_operations_router

from providers.mpesa.routes import ROUTERS as MPESA_ROUTERS
from routers import (
    admin, auth, authorizations, checkout, developer, finance, gateway_admin, health,
    loanhub_fee_preview, loanhub_intent_preview, loanhub_signed_handshake, loanhub_signed_intent_preview, loanhub_funding_accounts, loanhub_funding_status, loanhub_master_binding, mandates, merchant_network_admin, notifications, operations,
    payments, platform, portal, provider_catalog, providers, public, tenant_credentials, tenant_lending_dashboard, tenant_management, tenant_portal, tenant_reconciliation, tenant_reconciliation_cases, tenant_reconciliation_operations, tenant_reconciliation_alerts, tenant_push_operations, tenant_reporting, ws,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(platform.router)
api_router.include_router(auth.router)
api_router.include_router(notifications.router)
api_router.include_router(admin.router)
api_router.include_router(gateway_admin.router)
api_router.include_router(loanhub_funding_accounts.router)
api_router.include_router(loanhub_funding_status.router)
api_router.include_router(payments.router)
api_router.include_router(authorizations.router)
api_router.include_router(finance.router)
api_router.include_router(mandates.router)
api_router.include_router(operations.router)
api_router.include_router(checkout.router)
api_router.include_router(developer.router)
api_router.include_router(tenant_management.tenant_router)
api_router.include_router(tenant_management.admin_router)
api_router.include_router(tenant_portal.router)
api_router.include_router(tenant_portal.admin_router)
api_router.include_router(tenant_credentials.router)
api_router.include_router(tenant_lending_dashboard.router)

from routers.lending_onboarding import router as lending_onboarding_router
api_router.include_router(lending_onboarding_router)
from routers.lending_mpesa import router as lending_mpesa_router
api_router.include_router(lending_mpesa_router)
from routers.lending_mpesa_requests import router as lending_mpesa_requests_router
api_router.include_router(lending_mpesa_requests_router)
api_router.include_router(tenant_reporting.router)
api_router.include_router(tenant_reconciliation.router)
api_router.include_router(tenant_reconciliation_cases.router)
api_router.include_router(tenant_reconciliation_operations.router)
api_router.include_router(tenant_reconciliation_alerts.router)
api_router.include_router(tenant_push_operations.router)
api_router.include_router(merchant_network_admin.router)
api_router.include_router(mpesa_pass_through_preview_router)
api_router.include_router(mpesa_pass_through_operations_router)
api_router.include_router(loanhub_master_binding.router)
api_router.include_router(loanhub_fee_preview.router)
api_router.include_router(loanhub_intent_preview.router)
api_router.include_router(loanhub_signed_handshake.router)
api_router.include_router(loanhub_signed_intent_preview.router)
api_router.include_router(providers.router)
api_router.include_router(public.router)
api_router.include_router(portal.router)
api_router.include_router(provider_catalog.router)
api_router.include_router(ws.router)

for provider_router in MPESA_ROUTERS:
    api_router.include_router(provider_router)

from routers.iveri_drafts import router as iveri_drafts_router
api_router.include_router(iveri_drafts_router)

from routers.iveri_admin import router as iveri_admin_router
api_router.include_router(iveri_admin_router)

from routers.iveri_agreements import router as iveri_agreements_router
api_router.include_router(iveri_agreements_router)

from routers.payment_capabilities import router as payment_capabilities_router
api_router.include_router(payment_capabilities_router)

from routers.collections import router as collections_router
api_router.include_router(collections_router)

from routers.card_playground import router as card_playground_router
api_router.include_router(card_playground_router)
from routers.card_discovery import router as card_discovery_router
api_router.include_router(card_discovery_router)
from routers.customers import router as customers_router
api_router.include_router(customers_router)

from routers.card_batches import router as card_batches_router
api_router.include_router(card_batches_router)

from routers.card_refunds import router as card_refunds_router
api_router.include_router(card_refunds_router)

from routers.card_payment_requests import router as card_payment_requests_router
api_router.include_router(card_payment_requests_router)

from routers.card_pos import router as card_pos_router
api_router.include_router(card_pos_router)

from routers.iveri_settlements import router as iveri_settlements_router
api_router.include_router(iveri_settlements_router)

from routers.iveri_commissions import router as iveri_commissions_router
api_router.include_router(iveri_commissions_router)

from routers.iveri_billing import router as iveri_billing_router
from routers.iveri_invoice_rehearsal import router as iveri_invoice_rehearsal_router
api_router.include_router(iveri_billing_router)
api_router.include_router(iveri_invoice_rehearsal_router)

from routers.iveri_payfac import router as iveri_payfac_router
api_router.include_router(iveri_payfac_router)

from routers.mpesa_collection_monitor import router as mpesa_collection_monitor_router
api_router.include_router(mpesa_collection_monitor_router)
