# Ithute Pay

Ithute Pay is the centralized payment and payment-orchestration platform for **all Ithute Solutions products** and for **approved external/public projects**. Consumer systems integrate with one Ithute Pay API instead of embedding provider credentials or duplicating direct M-PESA integration logic in every project. Direct M-PESA is the only approved runtime payment provider; retired providers are not available for new transactions.

Ithute Pay owns the payment-provider boundary, routing, payment lifecycle, accounting records, reconciliation, settlements, webhooks, audit and sandbox certification. LoanHub is one consumer of the platform, not the platform's defining use case.

## Central consumer model

The existing `Merchant -> Application -> ApiKey` model is the canonical integration boundary.

- **Ithute-owned projects:** Ithute Solutions is the business/merchant boundary and each product is represented by its own test/live application, credentials, scopes, webhooks and transaction namespace.
- **External/public projects:** each external organization is its own merchant and each of its systems is an application under that merchant.
- **Partner/VCL testing:** `portal.pay.ithute.co.ls` is a consumer testing portal using test application credentials. It is not a super-admin portal.
- **No direct provider duplication:** when Ithute Pay already supports a payment capability, new Ithute projects should integrate with Ithute Pay rather than implementing their own provider connection.

The stable platform contract is exposed at `GET /api/v1/platform`. The full architectural rule is documented in `docs/CENTRAL_PAYMENT_PLATFORM.md`.

## Public surfaces

- `https://pay.ithute.co.ls` — Ithute Pay management application.
- `https://api.pay.ithute.co.ls` — canonical API used by Ithute and external projects.
- `https://portal.pay.ithute.co.ls` — partner/VCL sandbox and certification portal.

## Architecture

- `apps/backend/` — FastAPI, SQLAlchemy, Alembic, provider integrations, Celery workers and payment services.
- `apps/frontend/` — Next.js management, consumer testing and public payment interfaces.
- `packages/sdk-python/` — Python client SDK.
- `packages/sdk-typescript/` — TypeScript client SDK.
- `deploy/` — Nginx, systemd, container and VPS deployment assets.
- `docs/` — central-platform, API, security, sandbox, deployment and integration guides.
- `compose.yaml` — local/sandbox stack with PostgreSQL, Redis, the unified application container and Nginx.

The unified application image runs FastAPI on port `8001`, Next.js on port `3001`, and the Celery worker/beat processes under the project supervisor. Nginx exposes the HTTP surfaces.

## iPay sign-in

Use the local email and password form at /login for staff or /login?view=business for merchants. iPay checks its own active users, roles and memberships. Existing local passwords remain valid. External identity tokens cannot provision administrators, sign in or refresh sessions.

Customers and the non-admin QA tester use the local iPay form on cards.pay.ithute.co.ls. This service has an isolated credential store so a card login cannot grant dashboard access. Provision customers by invitation and migrate only verified ownership IDs. See [customer onboarding](apps/backend/CUSTOMER_ONBOARDING.md). Neither surface accepts a merchant API key for human sign-in.

In-app alerts remain available. Central device registration is retired. External push delivery stays off unless separately configured with a push-only bearer credential.

## Main capabilities

- Multi-tenant merchant/application isolation
- C2B / payment collections
- B2C / payouts
- B2B / transfers
- Transaction queries and refresh
- Reversals/refunds
- Hosted/public checkout and payment links
- Provider configuration and routing
- Direct M-PESA provider integration and isolated simulator/sandbox testing
- Mandates, authorizations and direct debit
- Fees, settlements and reconciliation
- Double-entry-oriented finance records
- Signed webhooks and idempotent requests
- Audit logs and realtime dashboard events
- Partner/VCL testing workspace
- Python and TypeScript SDKs
- Local iPay email and password sign-in

## Data ownership rule

Ithute Pay stores payment-domain data only. The consuming application continues to own its business-domain records.

For example, LoanHub keeps loans and borrowers, RSL POS keeps sales, Mailbox DNS keeps subscriptions/mail records, and an external merchant keeps its own customer/business data. Those systems send references and approved metadata to Ithute Pay and reconcile payment state through the API and signed webhooks.

Consumer projects must not connect directly to the Ithute Pay database or another consumer's data.

## Local sandbox

```bash
cp .env.example .env
# Replace every CHANGE_THIS / placeholder credential in .env.
docker compose up -d --build
```

The default public Docker endpoint is `http://localhost:8081`.



Do not run the stack with placeholder passwords or secrets. `compose.yaml` requires an explicit database password rather than silently supplying a production-unsafe fallback.

## Validation

The repository-level `.github/workflows/ithute-pay.yml` gate compiles the backend, runs local authentication-integration and central-platform contract tests, and type-checks, lints and production-builds the Next.js frontend when Ithute Pay or its central Auth/Push contracts change. `VALIDATION_REPORT.md` records the earlier full product validation baseline; provider-specific and Playwright suites can still be run for deeper release testing.

## Production security boundary

Production credentials must remain server-side and must never be committed to the repository, bundled into Next.js, embedded in client applications or copied into public documentation. Use the authenticated provider configuration flow or deployment secret management.

Real-money provider activation is separate from simulator/sandbox functionality. Production operation requires the official provider application credentials, registered origins/callbacks, provider verification and any required approval or certification.

Review `docs/CENTRAL_PAYMENT_PLATFORM.md`, `docs/SECURITY.md`, `docs/ADMIN_PRODUCTION_DEPLOYMENT.md` and `docs/DEPLOYMENT.md` before a live deployment.

## LoanHub integration

LoanHub consumes Ithute Pay as one first-party payment client. It should not duplicate payment-provider credentials or provider-specific business logic inside the lending application. See `docs/LOANHUB_INTEGRATION.md` and `docs/GATEWAY_MIDDLEMAN_ARCHITECTURE.md` for the compatibility/integration details.
