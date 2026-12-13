# iPay integration for multi-company lending platforms

This is the server-to-server contract for systems such as LoanHub. LoanHub was
reviewed as a read-only reference: borrower checkout, normal and partial loan
repayments, early settlement, disbursements, mandate collections, payment
status, reversals, top-ups and payment accounting. No LoanHub code or settings
are changed by this release.

## Company boundary

Each lender/company must have its own iPay merchant and a separate application
for each environment. On the lending server, keep a trusted mapping from its
immutable company ID to iPay merchant ID, test/live application ID and secret
reference for each required scope. A company owner must never receive another
company's key. Use a server-side secret manager; no key, provider credential
or webhook secret belongs in browser code or arbitrary customer metadata.
Verify that the authenticated iPay merchant/application identity matches the
mapping before accepting results. A company ID in metadata is correlation
only, never authority to choose a merchant or provider account. A supplied
M-PESA business shortcode is a match against the application's own configured
profile, not permission to route through another company's account.

Tenant onboarding uses the existing membership, contract, KYC and shortcode
ownership checks. Tenant-created test apps and issued credentials are inactive
until reviewed; they are not ready simply because the key exists. The platform
administrator reviews each company binding and activates restricted test API
access. No live tenant dispatch is enabled by this work. Legacy merchant execution
stays unchanged.

### Reviewed company onboarding

1. Register each lending company as its own approved, verified own-shortcode
   merchant. Create a separate **inactive test** application in the business
   portal. Do not use the master merchant or another lender's application.
2. In Merchant network → Lending company API onboarding, choose the exact
   company and test application, then bind the immutable lending platform slug
   and external company UUID (e.g. the LoanHub company ID). The platform
   administrator can also call:
   `POST /api/v1/admin/lending/merchants/{merchant_id}/applications/{application_id}/binding`
   with `{"platform":"loanhub","external_company_id":"<company UUID>","confirm_test_only":true}`.
   A company, merchant, application and tenant contract can each have only
   one binding for test access. An existing identity cannot be reassigned.
3. The business owner/developer creates an exclusive
   `payments:capabilities:read` test credential under the selected application.
   Store the returned secret once in a server-side vault. It is inert until review.
4. The platform administrator reviews the exact stored identity and activates
   test access. API: `POST /api/v1/admin/lending/merchants/{merchant_id}/applications/{application_id}/activate-test`
   with `{"binding_id":"<binding UUID>","confirm_test_only":true}`.
   An unexpired dedicated discovery key is required. Incompatible keys must be
   revoked first. No live credentials or dispatch permissions are granted.
5. Call capabilities using the dedicated discovery key. Compare the
   `lending_company` object and top-level merchant, application, and environment
   with the trusted local company configuration. The SDK
   `verify_lending_company` / `verifyLendingCompany` helpers fail closed on
   mismatch, absent binding, unreviewed identity or any live/execution flag.
   Use separate keys for each workflow scope, not the discovery credential.
6. Owners/developers can issue, rotate (old key revoked atomically), and revoke
   restricted expiring test credentials after review. Disabling the application
   disables the binding and revokes every key. Revived access requires new keys
   and explicit administrator review. Suspended/expired tenant contracts
   block existing keys. Never reuse a shared lending-platform key.

Database revision `0073_lending_company_binding` is required **before** deploying
this code. It adds a constrained identity table without rewriting existing
merchant records. Run against a disposable database first; back up the iPay
database and use the approved migration release procedure. No LoanHub migration
is required.

## Discover the supported workflows

Use a dedicated active test credential with the exclusive
`payments:capabilities:read` scope:

```http
GET /api/v1/payments/capabilities?currency=LSL
Authorization: Bearer <company-specific-test-discovery-key>
```

The `lending_integration` object lists method, endpoint, current tenant
availability, required dedicated scope and idempotency-header requirements.
`execution_authorized` is always false. This is an inventory, not an execution
grant, a certification check, a provider health check or proof of any balance.
The response's merchant/application IDs are the caller's authenticated identity.

| Business activity | Existing iPay API / current tenant contract |
| --- | --- |
| Loan disbursement and payout quote | `/payouts`, `/payouts/quote` existing execution API; tenant locked. Synthetic reviewed disbursement and beneficiary proposals under `/payments/payfac`. |
| Borrower repayment, top-up and early settlement checkout | `/payment-intents`, `/checkout-sessions`, `/payment-links` existing APIs; tenant locked. Lender calculates amount and purpose. |
| Partial / installment repayment | `POST /payments/collections/loan-repayment-preview` synthetic planning including outstanding and mandate caps. |
| Recurring mandate preparation | `/payments/collections/mpesa-mandate-fixtures` synthetic fixtures; separate real `/mandates` API remains tenant locked. |
| Bulk loan collection | `POST /payments/collections/mpesa-batch-preview`, maximum 50 synthetic loans. |
| Upcoming / missed installments | `GET /payments/collections/mpesa-collection-schedule` 0–31 days; no job or retry executes. |
| Snapshot synchronization | `POST /payments/collections/lender-snapshots`, `GET /payments/collections/lender-snapshots/{loan_reference}`. |
| Recovery after lost response | New `POST /developer/payment-recovery`: recover local identity by original idempotency key. |
| Transaction/reversal/status and company funding reconciliation | Existing APIs remain tenant locked; no new financial access. |
| Events and webhook setup | Read-only tenant test events/endpoints; existing webhook registration/replay remains tenant locked. |

The platform does not calculate a lender's interest, approve loans, allocate
repayments to principal/interest, calculate early settlement discounts, or
finalize top-ups. Those remain authoritative lending-system decisions. Use decimal
major units for legacy payment/payout/checkout APIs (e.g. `"23.45"` = M23.45);
use integer minor units for the synthetic lender snapshot / batch / repayment
contract (2345 = M23.45).

## Recover an unknown request without submitting a second payment

Persist one idempotency key **before** submitting the original create action.
Store the key alongside company, application, business operation, loan and
installment reference, amount, currency and payment purpose. Never reuse it for
another operation of the same kind or another mandate/transaction parent.

If the result is lost or times out, use a different, dedicated
`payments:recovery:read` key for the **same application**:

```http
POST /api/v1/developer/payment-recovery
Authorization: Bearer <company-specific-recovery-key>
Content-Type: application/json

{"resource_type":"payout","idempotency_key":"synthetic-disbursement-001"}
```

The POST is read-only; the key is in the body so optional request HMAC binds
it. No provider call, financial write, replay, new transaction or funding
reservation occurs. It reads an existing idempotency record and verifies both
the associated application's and merchant's ownership of the underlying row.
Supported resource types: `payment_intent`, `payout`, `checkout_session`,
`payment_link`, `transfer`, `mandate`, `mandate_charge`, `reversal`.

Example local result:

```json
{
  "schema_version": "1.0",
  "merchant_id": "11111111-1111-4111-8111-111111111111",
  "application_id": "22222222-2222-4222-8222-222222222222",
  "resource_type": "payout",
  "public_id": "po_fixture",
  "parent_id": null,
  "status": "unknown",
  "amount": "23.45",
  "currency": "LSL",
  "source": "local_idempotency_record",
  "provider_queried": false,
  "financial_evidence": false,
  "retry_authorized": false
}
```

A mandate charge includes its parent mandate public ID; a reversal includes
its parent transaction ID. A 404 means no matching accessible local record,
including a mismatched/corrupt binding. It does **not** establish that money
did not move. In particular an older operation may have failed before a local
idempotency record was saved. Keep the original loan workflow unresolved;
reconcile manually or use separately authorized provider-status/status APIs.
Do not start a new transaction based on a 404, unknown, pending, timeout or
local success. No credentials, phone numbers, checkout tokens, request hashes
or arbitrary stored provider responses are returned.

The recovery scope cannot be combined with other scopes and cannot call
payment, provider status, webhook or discovery routes. Approved tenants can
use it with active test apps only; existing non-tenant merchants can use a
separately administrator-issued recovery key matching their test or live
application. No live tenant credentials, settings or authorization are created.
Tenant test key issuance/rotation remains inert while the application is inactive.

## SDK example

The Python and TypeScript source SDKs include lending workflow methods. Existing
class names and API-key prefixes remain compatible. Use the `IPayClient` alias.

```python
from paybridge import IPayClient, IPayError

# Resolve independently via the authenticated company's stored mapping.
client = IPayClient(company_recovery_key, base_url=ipay_api_base, sign_requests=True)
try:
    result = client.recover_payment("payout", original_idempotency_key)
except IPayError as error:
    # HTTP failure is not a confirmed provider decline. Hold for reconciliation.
    raise
assert result["application_id"] == expected_company_application_id
assert result["merchant_id"] == expected_company_merchant_id
```

Use distinct discovery, collection rehearsal, customer, disbursement submission,
disbursement read, events and recovery keys as required. SDK methods do not
override server scopes, activate apps, or grant product access. Neither SDK
automatically repeats a failed request. Optional HMAC signs the exact JSON body
and path, with a fresh timestamp and nonce. Set `sign_requests=True` (Python)
or `signRequests: true` (TypeScript) when required. The TypeScript signed client
requires server-side Web Crypto (e.g. a supported modern Node runtime).
Use HTTPS in every remote environment.

## Integration acceptance

Before actual tenant execution: complete company-specific merchant onboarding,
provider authorization and credential activation; prove two-company isolation,
confirm direct merchant routing and settlement, certify consent/mandates,
verify duplicate/out-of-order signed payment events and immutable reference
mapping, and reconcile the provider outcome against the exact amount/currency
and original company-owned record. Treat redirects, previews, recovery records,
synthetic events and unverified callbacks as nonfinancial evidence.

M-PESA scheduling remains a read-only rehearsal and iVeri dispatch remains
locked. This work does not authorize automatic debits, speculative retries
or changes to LoanHub.

## Direct M-PESA lending payment preflights (Phase 3A)

Use a separate **expiring test key** with the exclusive
`payments:lending:mpesa:test` scope on the reviewed company binding. The
following endpoints cannot be used with an unbound application, wildcard,
live key or another scope. All inputs use minor units (100 = M1.00) and opaque
UUIDs, not phone numbers, merchant credentials or caller-supplied shortcodes.

| Method and endpoint (relative to /api/v1) | Purpose |
| --- | --- |
| POST /payments/lending/mpesa/disbursement-preview | Company-funded new loan or cash top-up payout preflight |
| POST /payments/lending/mpesa/checkout-preview | Full installment, partial repayment or lender-quoted early settlement preflight |
| GET /payments/lending/mpesa/disbursement-plans?reference=... | Recover an existing local administrator-created disbursement plan |
| GET /payments/lending/mpesa/disbursement-plans/{plan_id} | Inspect that company's exact test plan |

Disbursement example (synthetic):

```json
{
  "customer_id": "550e8400-e29b-41d4-a716-446655440001",
  "loan_reference": "550e8400-e29b-41d4-a716-446655440002",
  "reference": "loan-operation-001",
  "purpose": "new_loan",
  "amount_minor": 50000,
  "currency": "LSL",
  "confirm_synthetic_only": true
}
```

For a top-up use `purpose: "top_up_cash"` and **only** the cash amount
LoanHub has approved for the borrower, not the replacement loan principal
or outstanding balance being refinanced. iPay does not calculate loan approval,
replacement principal or lender fees. The company funds the full borrower
amount, and any company-specific approved commission is a separate estimate.

For a checkout use the same fields and `purpose` of `installment`,
`partial_repayment` or `early_settlement`. Provide
`expected_snapshot_version` and `expected_snapshot_fingerprint` from the
current business-date lender snapshot. The snapshot must belong to the same
active customer and authenticated test application. Full installment requires
the exact remaining installment, partial repayment must be smaller, and no
payment can exceed the synthetic outstanding amount. For early settlement,
also submit `settlement_quote_reference` (opaque UUID) and
`settlement_quote_amount_minor` matching the requested amount exactly.
The lender owns the quote: the API does not verify its interest computation,
consent, or actual balance. A lender quote greater than the synthetic
outstanding requires further reconciliation, not an override.

Both preflights require the company's exact M-PESA sandbox application profile,
verified independent own-shortcode accounts, approved commercial terms and
explicit collection/payout capability. No fallback to another company,
production or the master wallet. Provider costs are unknown; company-approved
commission is an estimate, not a ledger entry. Duplicate reference checks inspect
existing test payment records across the company's applications/providers and
existing loan holds. An existing reference is blocked even if locally marked
failed; investigate it. Checks are read-only observations, not an atomic
reservation, authority to retry or a guarantee against all loan-level duplicates.

No public checkout URL, payout, transfer, provider request, settlement receipt,
fund reservation or financial posting is created. A prepared preflight is not
an approved disbursement. The existing independent administrator plan workflow
remains authoritative for its **non-executing** local plan; a developer can
recover its status without seeing internal reviewer identities or profile
credentials. A missing record is unresolved, never authority to retry. Durable
developer-submitted requests and actual hosted payment execution are separate
future stages. These preflights require revision 0073 from Phase 2 but introduce
no additional database migration.

### Phase 3B — Durable developer-submitted M-PESA test requests

Issue a separate, expiring and reviewed test credential with exactly
`payments:lending:mpesa:requests:test`. It is not interchangeable with the
discovery, preflight, financial execution or administration scopes. First use
the Phase 3A preflight credential to validate the synthetic payload shown
above; the request API independently repeats that validation before persisting.
No real borrower data should be sent.

| Method and path (relative to /api/v1) | Purpose |
|---|---|
| POST /payments/lending/mpesa/requests/disbursement | Save a synthetic new-loan or cash top-up request |
| POST /payments/lending/mpesa/requests/checkout | Save a synthetic installment, partial repayment or early settlement request |
| GET /payments/lending/mpesa/requests?limit=50&after=... | Cursor-paginated local requests |
| GET /payments/lending/mpesa/requests/recover?reference=... | Recover the original request by its company reference |
| GET /payments/lending/mpesa/requests/{request_id} | Retrieve local request identity and original terms |
| GET /payments/lending/mpesa/requests/{request_id}/reconciliation | Recheck local terms, route, snapshot and blockers |
| POST /payments/lending/mpesa/requests/{request_id}/cancel | Cancel the local request using `{"expected_version":0}` |

Both create endpoints take the same typed preflight payload and require the
caller's stable `Idempotency-Key` (8–80 letters, digits, underscores, periods,
colons or hyphens; starting with a letter or digit). Persist the business reference and original key in the
lender's own company-specific outbox before submitting. A repeat of the same
normalized terms and key returns the original local identity, including after
cancellation. Changed terms with the same key, a different key for the same
company reference, and a second prepared request for the same company loan
are rejected with HTTP 409. No automatic retry or fallback. On timeout recover
the original reference; a missing record is not financial evidence and does not
authorize a new key. Cancellation transitions prepared version 0 to cancelled
version 1; repeating the cancellation with the original version is safe. The
original reference and key remain reserved; cancellation releases only the
local open-loan guard. A separate request may be prepared under a new reference
after the original is cancelled and preflight is valid.

The local record retains the company binding, app, synthetic customer, opaque
loan reference, validated minor-unit amount, request fingerprint, and preflight
snapshot. Local reconciliation checks whether these still match current
configuration. It is **not** a provider status enquiry, financial receipt or
permission to collect or disburse. No payer checkout URL, actual mandate,
provider call, financial ledger entry, funds reservation or execution is
created. This local identity guard does not claim to serialize every existing
financial API or replace the provider's idempotency contract.

Python and TypeScript SDKs expose create, list, recover, get, reconcile and
cancel methods for these endpoints; callers must instantiate a separate
request-scoped client per company. Upgrade the iPay database to revision
`0074_lending_mpesa_requests` before deploying Phase 3B. The additive revision
preserves references and refuses downgrade if durable requests exist.

### Phase 3C — Local notifications and batch review

Use the same dedicated company test request credential. Under
`/api/v1/payments/lending/mpesa/requests`:

- GET `/events?limit=50` lists the newest local transitions. Pass
  `before=next_before` for older pages. Poll again from the newest page with
  overlap; deduplicate by company, application and event ID and use the highest
  version per request. Refresh the request itself if delivery order is unclear.
  Only new transitions after this release generate events, not historical
  requests or duplicate submissions. No borrower details are included.
- GET `/webhook-preview?event_id=evt_...` returns an offline sample for testing
  a receiver. Compute HMAC-SHA256 over the ASCII timestamp, a period and the
  exact UTF-8 body, comparing the hex digest with v1 in X-IPB-Signature.
  The public test key is `ipay-lending-offline-fixture-v1`. Anyone can sign
  these samples; never trust them on a production endpoint. No external push
  delivery is enabled. Prepared and cancelled are local states, not payments.
- POST `/reconcile-batch` with `{"request_ids":["<UUID>"]}` accepts 1–20
  distinct IDs, preserving input order. Mixed or unknown ownership returns
  404 without partial results. Poll this read-only operation from your own
  scheduler; it does not query the provider, retry, book a payment, or settle a loan.
  Review flagged entries individually. No additional migration beyond 0074.

### Phase 3D — Controlled test notification delivery (off by default)

No ordinary or wildcard subscriber receives lending events. An operator must
first verify a dedicated HTTPS test receiver and provision an enabled endpoint
for the exact merchant and test application with a unique generated private
signing secret. Subscribe to exactly `lending.rehearsal.mpesa.prepared` and
`lending.rehearsal.mpesa.cancelled`. The operator setting LENDING_TEST_WEBHOOKS
is a JSON map on API and workers, default {}. Each application UUID maps to
an object with merchant_id, endpoint_id, url (exact HTTPS hostname and simple
path, port 443), ipv4 (reviewed public address) and secret_sha256 (lowercase
hex digest of the endpoint secret). Do not put the secret in this map. Remove
the entry on all instances or disable the endpoint to stop future attempts.
No old events are backfilled. Approval is checked at enqueue and delivery;
already in-flight HTTP requests cannot be recalled. Address or key changes
require operator review. Use separate test receivers and keys from live ones.

The worker uses the pinned address with original TLS hostname, no redirects
or environment proxies. Verify the raw-body signature as in Phase 3C using
the actual private endpoint secret, never the sample key. Reject stale timestamps
(e.g. beyond 300 seconds), mismatched company/application and unexpected types.
Deduplicate by signed event ID. A crash after receipt may cause redelivery.
Respond with 2xx after durable acceptance. Network errors, 408, 429 and 5xx
are retried after at least 1, 5, 30 and 120 minutes by the existing minute
scheduler and worker. Other non-2xx results are terminal. Reconcile through
the event feed if a notification fails. No manual replay via generic routes.

GET /api/v1/payments/lending/mpesa/requests/delivery?event_id=evt_...
returns not_queued, pending, retrying, delivered, failed or cancelled, with
attempt count, last HTTP status and next attempt time. Python: lending_mpesa_delivery;
TypeScript: lendingMpesaDelivery. Delivered means HTTP acceptance of a test
notification only, never funds movement or a verified loan repayment.

### Business portal: sandbox playground

Choose an application linked to a reviewed test company under Developer
integrations, then Playground. Owners and developers use their current portal
session; no developer secret is entered. The selector lists up to 50 active
test customers and 50 latest-per-loan snapshots for the current Maseru
business date. Supply synthetic records through the customer and snapshot
APIs first. Refresh after updating fixtures. A new loan uses a generated
UUID; the top-up scenario requires a listed loan and the amount is cash
only. For settlement enter a synthetic lender quote ID and its exact amount.
The lender owns quote correctness. The playground converts LSL to minor
units and shows the equivalent public preview request and response.
Neither a successful preview nor an estimated commission is a provider
confirmation. No developer credential is tested by this portal workflow.
